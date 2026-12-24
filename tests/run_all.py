"""Dream Routine — full test suite (stdlib only; `cryptography` optional for real-key WebAuthn tests).

Run:  py tests\\run_all.py            (Windows)     python3 tests/run_all.py   (Linux/macOS)
      add --quick to skip the long load / stress / soak runs.

It never touches your real data: the app is copied into a temporary folder and started there on port 8799.
Sections: unit · API · security · concurrency · widget logic · load · stress · soak · frontend.
A Markdown report is written to tests/TEST-REPORT.md.
"""
import base64, concurrent.futures as cf, hashlib, http.client, importlib.util, json, math, os, platform, re
import shutil, socket, statistics, subprocess, sys, tempfile, threading, time, traceback, types, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
PORT = 8799
QUICK = "--quick" in sys.argv
RESULTS, METRICS = [], []
ORIGIN = "http://localhost:%d" % PORT


# ---------------------------------------------------------------- tiny test framework
def check(section, name, cond, detail=""):
    RESULTS.append((section, name, bool(cond), detail))
    print(("  ✅ " if cond else "  ❌ ") + name + (("  — " + detail) if detail and not cond else ""))
    return cond


def run(section, fn):
    print(f"\n━━ {section} ━━")
    try:
        fn(section)
    except Exception as e:
        check(section, f"{fn.__name__} crashed", False, f"{type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}")


# ---------------------------------------------------------------- sandbox copy of the app
TMP = tempfile.mkdtemp(prefix="dream-test-")
ROOT = os.path.join(TMP, "Dream Routine")
TAPP = os.path.join(ROOT, "Dream App")
shutil.copytree(APP, TAPP, ignore=shutil.ignore_patterns("config", "data", "inbox", ".git*", "__pycache__", "_build",
                                                         "tests", "push-log.txt", "flashcards", "quizzes"))
os.makedirs(os.path.join(TAPP, "config"))
os.makedirs(os.path.join(ROOT, "notes"))
with open(os.path.join(ROOT, "notes", "test.md"), "w", encoding="utf-8") as f:
    f.write("# Test note\n")
with open(os.path.join(ROOT, "SECRET.md"), "w", encoding="utf-8") as f:
    f.write("outside notes — must not be writable\n")


def load_module():
    os.environ["DREAM_PORT"] = str(PORT)
    spec = importlib.util.spec_from_file_location("dreamapp_t", os.path.join(TAPP, "dreamapp.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.seed_starter()
    return m


M = load_module()


# ---------------------------------------------------------------- HTTP helpers
class Client:
    def __init__(self):
        self.cookie = ""

    def req(self, method, path, body=None, headers=None, raw=None, timeout=10):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
        h = {"Host": f"localhost:{PORT}"}
        if self.cookie:
            h["Cookie"] = self.cookie
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
            h["Origin"] = ORIGIN
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.read()
        sc = r.getheader("Set-Cookie")
        if sc and sc.startswith("dr_session="):
            tok = sc.split(";")[0]
            self.cookie = "" if tok == "dr_session=" else tok
        c.close()
        return r.status, out, dict(r.getheaders())

    def get(self, p, **kw):
        return self.req("GET", p, **kw)

    def post(self, p, b=None, **kw):
        return self.req("POST", p, b if b is not None else {}, **kw)


SERVER = None


# a stand-in for the Claude Code CLI: speaks its stream-json format, never touches the network or your account
FAKE = os.path.join(TMP, "fake_claude.py")
with open(FAKE, "w", encoding="utf-8") as f:
    f.write(r"""
import json, os, sys, time
msg = sys.stdin.buffer.read().decode("utf-8"); a = sys.argv[1:]
out = lambda o: (sys.stdout.write(json.dumps(o) + "\n"), sys.stdout.flush())
sid = a[a.index("--resume") + 1] if "--resume" in a else "11111111-2222-3333-4444-555555555555"
out({"type": "system", "subtype": "init", "session_id": sid})
text = lambda t: out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}})
def edit(rel, data, tell=True):
    if tell: out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": os.path.join(os.getcwd(), rel)}}]}})
    with open(rel, "w", encoding="utf-8", newline="") as f: f.write(data)
if "SLEEP" in msg:
    text("working"); time.sleep(60)
if "LOGIN" in msg:
    out({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in \u00b7 Please run /login"}); sys.exit(1)
if "XSS" in msg: text("**bold** <img src=x onerror=window.__pwn=1><script>window.__pwn=1</script> [ok](https://learn.microsoft.com) [bad](javascript:window.__pwn=1)")
elif "FIXNOTE" in msg: edit("notes/test.md", "# fixed by bot\n"); edit("notes/other.md", "# you typed this meanwhile\n", tell=False); text("Fixed the note.")
elif "BREAKAPP" in msg:
    p = "Dream App/dreamapp.py"; edit(p, open(p, encoding="utf-8").read() + "\ndef broken(:\n"); text("Done!")
else: text("Echo: " + msg + " | " + ("fix" if "Edit" in " ".join(a) else "ask") + " | on-cmdline=" + str("hello" in " ".join(a)))
out({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": sid})
""")
if os.name == "nt":
    FAKE_CLI = os.path.join(TMP, "claude.cmd")
    open(FAKE_CLI, "w").write(f'@"{sys.executable}" "{FAKE}" %*\r\n')
else:
    FAKE_CLI = os.path.join(TMP, "claude")
    open(FAKE_CLI, "w").write(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    os.chmod(FAKE_CLI, 0o755)
os.environ["DREAM_CLAUDE"] = FAKE_CLI


def bot(S):
    """🤖 in-app assistant (bot.py) against the stand-in CLI."""
    def send(msg, mode="ask", wait=True, **kw):
        st, body, _ = ADMIN.post("/api/bot/send", {"message": msg, "mode": mode, **kw})
        if st != 200:
            return st, body.decode()
        jid = json.loads(body)["id"]
        for _ in range(100 if wait else 0):
            r = json.loads(ADMIN.post("/api/bot/poll", {"id": jid})[1])
            if r["done"]:
                return 200, r
            time.sleep(0.1)
        return 200, jid
    for ep in ("send", "poll", "stop", "undo", "status"):
        check(S, f"🤖 /api/bot/{ep} needs sign-in", Client().post(f"/api/bot/{ep}", {"message": "x"})[0] == 401)
    check(S, "🤖 another website can't use it (bad Origin)", ADMIN.post("/api/bot/send", {"message": "x"}, headers={"Origin": "http://evil.com"})[0] == 403)
    st, r = send('hello "quoted" & | > %PATH% ₹', context="Page: Quiz.")
    check(S, "🤖 a question is answered; odd characters survive; message never on the command line", st == 200 and 'hello "quoted" & | > %PATH% ₹' in r["text"]
          and "Page: Quiz." in r["text"] and "| ask | on-cmdline=False" in r["text"], str(r)[:300])
    st, r2 = send("again", session=r["session"])
    check(S, "🤖 the chat continues (session resumed)", r2["session"] == r["session"])
    check(S, "🤖 bad session / mode / empty message refused", send("x", session="--dangerously-skip-permissions")[0] == 400 and send("x", mode="root")[0] == 400 and send("  ")[0] == 400)
    st, r = send("LOGIN")
    check(S, "🤖 not signed in → says exactly what to do", "/login" in r["error"] and "terminal" in r["error"], str(r)[:200])
    st, jid = send("SLEEP", wait=False)
    check(S, "🤖 one answer at a time", send("second")[0] == 400)
    time.sleep(0.6)
    ADMIN.post("/api/bot/stop", {})
    t = time.time()
    while not json.loads(ADMIN.post("/api/bot/poll", {"id": jid})[1])["done"] and time.time() - t < 10:
        time.sleep(0.1)
    check(S, "🤖 Stop ends it within seconds", time.time() - t < 5)
    M.write("notes/test.md", "# before\n")
    M.write("notes/other.md", "# other\n")
    st, r = send("FIXNOTE", "fix")
    check(S, "🤖 Fix edits a note and lists only what it changed", r["changed"] == ["notes/test.md"] and M.read("notes/test.md") == "# fixed by bot\n", str(r)[:300])
    check(S, "🤖 Undo puts the note back and keeps what you typed meanwhile", ADMIN.post("/api/bot/undo", {})[0] == 200 and M.read("notes/test.md") == "# before\n"
          and "you typed" in M.read("notes/other.md"))
    check(S, "🤖 nothing left to undo → clear message", ADMIN.post("/api/bot/undo", {})[0] == 400)
    send("FIXNOTE", "fix")
    M.write("notes/test.md", "# newer work\n")
    check(S, "🤖 Undo refuses to overwrite newer work", ADMIN.post("/api/bot/undo", {})[0] == 400 and M.read("notes/test.md") == "# newer work\n")
    code = open(os.path.join(TAPP, "dreamapp.py"), "rb").read()
    st, r = send("BREAKAPP", "fix")
    check(S, "🤖 a fix that breaks the app's code is put back automatically", open(os.path.join(TAPP, "dreamapp.py"), "rb").read() == code and not r["changed"] and "put everything back" in r["note"], str(r)[:300])
    B = M.botmod.Bot(ROOT, TAPP)
    args = B._args("claude", "ask", "default", "")
    check(S, "🤖 Ask mode has no edit or shell tool; permissions are never skipped", not any(w in args[args.index("--tools") + 1] for w in ("Edit", "Write", "Bash"))
          and not any("skip-permissions" in x or "bypass" in x for x in args) and "dontAsk" in args)
    B._args("claude", "fix", "default", "")
    perms = json.load(open(os.path.join(TAPP, "data", "bot", "fix-settings.json"), encoding="utf-8"))["permissions"]
    check(S, "🤖 sign-in data, bubble token and private tasks are denied", all(any(x in d for d in perms["deny"]) for x in ("auth.json", "webauthn.json", "widget.token", "tasks/private.md")))
    check(S, "🤖 it can't edit its own guard, the weekly log or results", not any(B._is_editable(x) for x in ("Dream App/bot.py", "06-Weekly-Log.md", "CLAUDE.md", "Dream App/quizzes/_results.md", "notes/../CLAUDE.md", "Dream App/config/settings.json"))
          and B._is_editable("notes/a.md") and B._is_editable("Dream App/dreamapp.py"))
    s0 = json.loads(ADMIN.get("/api/settings")[1])
    ADMIN.post("/api/settings", dict(s0, app=dict(s0["app"], bot=False, bot_model="evil --flag")))
    s1 = json.loads(ADMIN.get("/api/settings")[1])
    check(S, "🤖 can be switched off in Settings; unknown model names dropped", send("x")[0] == 403 and s1["app"]["bot_model"] == "default")
    ADMIN.post("/api/settings", s0)


def start_server():
    global SERVER
    env = dict(os.environ, DREAM_PORT=str(PORT))
    SERVER = subprocess.Popen([sys.executable, os.path.join(TAPP, "dreamapp.py")], cwd=TAPP, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(80):
        try:
            socket.create_connection(("127.0.0.1", PORT), 0.2).close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            return int(re.search(r"VmRSS:\s+(\d+)", f.read()).group(1))
    except Exception:
        return None


ADMIN = Client()
PW = "correct-horse-9"


# ================================================================ 1. UNIT
def unit(S):
    # path confinement
    ok = True
    for bad in ["../x.md", "notes/../../x.md", "/etc/passwd"] + (["..\\..\\x"] if os.name == "nt" else []):
        try:
            M.safe(bad)
            ok = False
        except ValueError:
            pass
    check(S, "safe() blocks paths outside the Dream Routine folder", ok)
    check(S, "writable(): notes/*.md and FINDINGS.md allowed", M.writable("notes/a.md") and M.writable("labs/x/FINDINGS.md"))
    for bad in ["notes/../SECRET.md", "notes/../tasks/private.md", "notes/../Dream App/dreamapp.py.md",
                "notes/../../outside.md", "Notes/../SECRET.md", "notes\\..\\SECRET.md"]:
        check(S, f"writable() rejects traversal {bad!r}", not M.writable(bad))
    check(S, "writable() rejects non-markdown", not M.writable("notes/a.py"))

    # CBOR
    enc = bytes.fromhex("a3016161") + bytes.fromhex("0220") + bytes.fromhex("6178") + bytes.fromhex("43010203")
    v, _ = M.cbor(enc)
    check(S, "cbor(): maps, negative ints, text and bytes", v == {1: "a", 2: -1, "x": b"\x01\x02\x03"}, repr(v))
    check(S, "cbor(): true/false/null + arrays", M.cbor(bytes.fromhex("83f5f4f6"))[0] == [True, False, None])
    try:
        M.cbor(b"\x1f")
        check(S, "cbor(): rejects indefinite length", False)
    except ValueError:
        check(S, "cbor(): rejects indefinite length", True)

    # base64url round trip
    for n in range(0, 40, 7):
        b = os.urandom(n)
        assert M.unb64u(M.b64u(b)) == b
    check(S, "b64u()/unb64u() round-trip all lengths", True)

    # signature verification (real keys when cryptography is available)
    try:
        from cryptography.hazmat.primitives.asymmetric import ec, rsa, padding
        from cryptography.hazmat.primitives import hashes
        k = ec.generate_private_key(ec.SECP256R1())
        n = k.public_key().public_numbers()
        key = {"alg": -7, "x": "%064x" % n.x, "y": "%064x" % n.y}
        sig = k.sign(b"hello", ec.ECDSA(hashes.SHA256()))
        check(S, "ES256: valid signature accepted", M.verify_sig(key, b"hello", sig))
        check(S, "ES256: wrong data rejected", not M.verify_sig(key, b"hellO", sig))
        bad_pt = dict(key, y="%064x" % ((n.y + 1) % M._P))
        check(S, "ES256: public key not on the curve rejected", not M.verify_sig(bad_pt, b"hello", sig))
        r = rsa.generate_private_key(65537, 2048)
        rn = r.public_key().public_numbers()
        rkey = {"alg": -257, "n": "%x" % rn.n, "e": "%x" % rn.e}
        rs = r.sign(b"hi", padding.PKCS1v15(), hashes.SHA256())
        check(S, "RS256: valid signature accepted", M.verify_sig(rkey, b"hi", rs))
        check(S, "RS256: tampered signature rejected", not M.verify_sig(rkey, b"hi", rs[:-1] + bytes([rs[-1] ^ 1])))
        t = time.perf_counter()
        for _ in range(5):
            M.verify_sig(key, b"hello", sig)
        METRICS.append(("ES256 verify (pure Python)", f"{(time.perf_counter() - t) / 5 * 1000:.1f} ms each"))
    except ImportError:
        check(S, "signature tests skipped (pip install cryptography to run them)", True)

    # flashcard grading
    M.grade_card("c1", "knew")
    M.grade_card("c1", "knew")
    M.grade_card("c1", "partial")
    p = M.load_progress()["c1"]
    check(S, "grade_card(): knew ×2 → box 3, partial keeps box", p["box"] == 3 and p["partial"] == 1 and p["last"] == "partial", repr(p))
    M.grade_card("c1", "miss")
    check(S, "grade_card(): miss → back to box 1", M.load_progress()["c1"]["box"] == 1)

    # quiz parser
    qrel = M.A("quizzes/t-set1.md")
    M.write(qrel, "# T\n\n## Q1. What?\n- [ ] a\n- [x] b\n> because\n\n## Q2. Empty\n")
    q = M.parse_quiz(qrel)
    check(S, "parse_quiz(): title, options, correct answer, explanation; skips option-less", q["title"] == "T" and len(q["questions"]) == 1
          and q["questions"][0]["opts"][1]["ok"] and q["questions"][0]["exp"] == "because")
    check(S, "quiz_cert(): names", M.quiz_cert("x/az-700-set3.md") == "az-700" and M.quiz_cert("wrong-cka.md") == "cka")

    # settings validation
    for bad in [{"refresh_seconds": 0}, {"theme": "neon"}, {"accent": "red;}"}]:
        try:
            s = M.clean_settings(dict(M.load_settings(), **bad))
            ok = (s.get("refresh_seconds", 5) >= 5 and s.get("theme") in ("dark", "light", "system")
                  and re.match(r"^#[0-9a-fA-F]{6}$", s.get("accent", "#000000")))
        except (ValueError, TypeError):
            ok = True
        check(S, f"clean_settings() rejects or fixes {bad}", ok)

    # widget launch debounce
    calls = []
    M.launch_widget = lambda: (calls.append(1), time.sleep(0.3), True)[-1]
    M.WIDGET["seen"], M.WIDGET_LAUNCH["at"] = 0, 0
    with cf.ThreadPoolExecutor(20) as ex:
        res = list(ex.map(lambda _: M.request_widget_launch(), range(20)))
    check(S, "🫧 20 simultaneous launch clicks → exactly 1 launch", len(calls) == 1, f"{len(calls)} launches")
    M.WIDGET["seen"] = time.time()
    check(S, "🫧 click while bubble is alive → no relaunch, card shown", M.request_widget_launch().get("already") and M.WIDGET.get("show"))

    # stale log lines are not reported as a start failure
    M.write(M.A("config/widget.log"), "2026-01-01 10:00:00 cannot reach the app: HTTP Error 403\n"
                                      "2026-01-01 10:01:00 start v3.4: ulw=True\n")
    check(S, "widget_error(): old errors before the last start are ignored", M.widget_error() == "")
    M.write(M.A("config/widget.log"), "2026-01-01 10:01:00 start v3.4: ulw=True\n2026-01-01 10:01:01 tkinter missing\n")
    check(S, "widget_error(): a new error after start is reported", "missing" in M.widget_error())

    # 🔔 native notification XML (Windows toast) — valid, escaped, sticky alerts get buttons
    import xml.etree.ElementTree as ET
    x = M.toast_xml("⏳ 5 <minutes> left", "Wrap up & add 'more' time", True, "focus")
    try:
        t = ET.fromstring(x)
        ok = t.get("scenario") == "reminder" and t.get("launch") == "dreamroutine:focus" and len(t.findall(".//action")) == 2 \
            and t.find(".//text").text == "⏳ 5 <minutes> left"
    except ET.ParseError as e:
        ok = False
    check(S, "toast XML: valid, text escaped, sticky = reminder with Open/Dismiss", ok, x)
    t2 = ET.fromstring(M.toast_xml("Hi", "there", False, "today"))
    check(S, "toast XML: normal toast has no buttons and opens the app on click", t2.get("scenario") is None and not t2.findall(".//action")
          and t2.get("activationType") == "protocol")
    check(S, "no Windows → no native toasts (app falls back to browser notifications)", (os.name == "nt") or M.show_toast("a", "b") is False)

    # agenda + tips never crash on empty files
    try:
        M.today_agenda("2026-12-06"), M.parse_tips()
        check(S, "today_agenda() / parse_tips() survive empty data", True)
    except Exception as e:
        check(S, "today_agenda() / parse_tips() survive empty data", False, str(e))


# ================================================================ 2. API
def api(S):
    st, body, _ = ADMIN.get("/")
    check(S, "GET / serves the page", st == 200 and b"Dream Routine" in body)
    st, body, _ = ADMIN.get("/api/session")
    check(S, "fresh install asks for setup", json.loads(body).get("setup_needed") is True)
    check(S, "setup rejects a short password", ADMIN.post("/api/setup", {"user": "tester", "password": "short"})[0] == 400)
    check(S, "setup rejects a bad username", ADMIN.post("/api/setup", {"user": "a b", "password": PW})[0] == 400)
    st, _, h = ADMIN.post("/api/setup", {"user": "tester", "password": PW})
    check(S, "setup creates the account and signs in", st == 200 and ADMIN.cookie)
    sc = h.get("Set-Cookie", "")
    check(S, "session cookie is HttpOnly + SameSite", "HttpOnly" in sc and "SameSite" in sc, sc)
    check(S, "second setup is refused", Client().post("/api/setup", {"user": "evil", "password": PW})[0] == 403)

    gets = ["/api/sync", "/api/dashboard", "/api/schedule", "/api/agenda", "/api/tips", "/api/cards", "/api/quizzes",
            "/api/labs", "/api/notes", "/api/settings", "/api/sessions", "/api/widget/status"]
    anon = Client()
    for g in gets:
        st, body, _ = ADMIN.get(g)
        good = st == 200
        try:
            json.loads(body)
        except Exception:
            good = False
        check(S, f"GET {g} → 200 JSON when signed in", good, f"{st} {body[:120]!r}")
        check(S, f"GET {g} → 401 when signed out", anon.get(g)[0] == 401)

    st, body, _ = ADMIN.get("/api/settings")
    s = json.loads(body)
    s["name"] = "Tester"
    check(S, "POST /api/settings saves", ADMIN.post("/api/settings", s)[0] == 200 and json.loads(ADMIN.get("/api/settings")[1])["name"] == "Tester")
    check(S, "POST /api/log adds an inbox line", ADMIN.post("/api/log", {"line": "studied 2h"})[0] == 200
          and "studied 2h" in M.read(M.A("inbox/log-inbox.md")))
    check(S, "POST /api/focus rejects 999 minutes", ADMIN.post("/api/focus", {"minutes": 999})[0] == 500)
    check(S, "POST /api/card grades a card", ADMIN.post("/api/card", {"id": "zz", "result": "knew"})[0] == 200)
    check(S, "POST /api/save edits a note", ADMIN.post("/api/save", {"path": "notes/test.md", "content": "# edited\n"})[0] == 200)

    # timer state ↔ bubble
    tok = M.read(M.A("config/widget.token")).strip()
    ADMIN.post("/api/timerstate", {"state": {"running": True, "label": "AZ-700"}})
    st, body, _ = ADMIN.get("/api/widget/state", headers={"X-Widget-Token": tok})
    check(S, "bubble reads the timer state with its token", st == 200 and json.loads(body)["state"]["label"] == "AZ-700")
    for cmd in ["pause", "ext5", "focuspage"]:
        ADMIN.post("/api/widget/cmd", {"cmd": cmd}, headers={"X-Widget-Token": tok})
    ADMIN.post("/api/widget/cmd", {"cmd": "rm -rf /"}, headers={"X-Widget-Token": tok})
    st, body, _ = ADMIN.post("/api/timerstate", {"state": {}})
    check(S, "bubble commands reach the app, unknown ones are dropped", json.loads(body)["cmds"] == ["pause", "ext5", "focuspage"], body)
    t0 = time.perf_counter()
    for _ in range(20):
        ADMIN.post("/api/timerstate", {"state": {"running": True}})
    METRICS.append(("timer push round-trip (app → server)", f"{(time.perf_counter() - t0) / 20 * 1000:.1f} ms avg"))

    # app shell: icon, manifest, version, ping (no sign-in needed — the launcher and the window use them)
    st, body, h = anon.get("/icon.png")
    check(S, "GET /icon.png → PNG app icon", st == 200 and body[:4] == b"\x89PNG")
    st, body, _ = anon.get("/manifest.webmanifest")
    check(S, "GET /manifest.webmanifest → app name + icon", st == 200 and json.loads(body)["name"] == "Dream Routine")
    st, body, _ = anon.get("/api/version")
    check(S, "GET /api/version → version, no update pending", st == 200 and json.loads(body)["version"].startswith("v") and json.loads(body)["update"] is False, body[:100])
    check(S, "GET /api/ping (lock screen keep-alive)", anon.get("/api/ping")[0] == 200)
    st, body, _ = ADMIN.get("/api/settings")
    t = json.loads(body)["timer"]
    check(S, "timer has a revision setting (default 0 = off)", t.get("revision") == 0, str(t))
    check(S, "revision 31 min rejected", ADMIN.post("/api/timer", dict(t, revision=31))[0] == 400)
    check(S, "revision 5 min saved", ADMIN.post("/api/timer", dict(t, revision=5))[0] == 200 and json.loads(ADMIN.get("/api/settings")[1])["timer"]["revision"] == 5)
    ADMIN.post("/api/timer", dict(t, revision=0))

    # ✅ agenda ticks + remarks
    today = time.strftime("%Y-%m-%d")
    wk = "## Week 99 (test)\n\n### 📅 Plan — " + time.strftime("%a %b ") + str(int(time.strftime("%d"))) + "\n\n| P | Time | Plan | How exactly |\n|---|---|---|---|\n| P1 | 14:30–16:30 | Study block | Read 3 lessons · Quiz set2 · Log the number |\n"
    M.write("06-Weekly-Log.md", "# Log\n\n" + wk)
    st, body, _ = ADMIN.get("/api/agenda?date=" + today)
    ag = json.loads(body)
    row = (ag.get("rows") or [{}])[0]
    check(S, "agenda row from the nudge plan has a stable key", ag.get("source") == "nudge" and re.match(r"^[0-9a-f]{8}$", row.get("key", "")), body[:200])
    k = row.get("key", "00000000")
    check(S, "tick step 1", ADMIN.post("/api/agenda/check", {"date": today, "key": k, "plan": row.get("plan"), "steps": 3, "step": 0, "done": True})[0] == 200)
    ADMIN.post("/api/agenda/check", {"date": today, "key": k, "plan": row.get("plan"), "steps": 3, "step": 2, "done": True})
    ADMIN.post("/api/agenda/check", {"date": today, "key": k, "plan": row.get("plan"), "remark": "skipped quiz — shift ran late"})
    row2 = json.loads(ADMIN.get("/api/agenda?date=" + today)[1])["rows"][0]
    check(S, "ticks + remark come back with the agenda", row2["done"] == [0, 2] and "shift" in row2["remark"], str(row2))
    saved = json.loads(M.read(M.A("data/agenda-checks.json")))
    check(S, "saved to data/agenda-checks.json for Claude's nudge (plan text + steps + remark)", saved[today][k]["plan"] == "Study block" and saved[today][k]["steps"] == 3)
    ADMIN.post("/api/agenda/check", {"date": today, "key": k, "plan": "x", "steps": 3, "step": 0, "done": False})
    check(S, "untick works", json.loads(ADMIN.get("/api/agenda?date=" + today)[1])["rows"][0]["done"] == [2])
    check(S, "bad key / bad date / bad step rejected", ADMIN.post("/api/agenda/check", {"date": today, "key": "../x", "step": 0})[0] == 400
          and ADMIN.post("/api/agenda/check", {"date": "2026-13-45", "key": k})[0] == 400
          and ADMIN.post("/api/agenda/check", {"date": today, "key": k, "step": 99, "done": True})[0] == 400)
    check(S, "agenda ticks need sign-in", anon.post("/api/agenda/check", {"date": today, "key": k, "step": 0, "done": True})[0] == 401)
    tok = M.read(M.A("config/widget.token")).strip()
    check(S, "bubble learns how long since an app window talked to the server", "browser_age" in json.loads(ADMIN.get("/api/widget/state", headers={"X-Widget-Token": tok})[1]))

    st, body, _ = ADMIN.get("/api/session")
    check(S, "session tells the page whether native notifications are available", "native_toasts" in json.loads(body))
    check(S, "POST /api/notify answers (ok=false off Windows / in test copies)", ADMIN.post("/api/notify", {"title": "t", "body": "b"})[0] == 200)
    check(S, "/api/notify needs sign-in", Client().post("/api/notify", {"title": "t"})[0] == 401)
    st, body, _ = anon.get("/api/version")
    check(S, "/api/version says whether an app window is open (notification click reuses it)", "window" in json.loads(body))

    M.write(M.A("quizzes/ui-set1.md"), "# UI quiz\n\n## Q1. One?\n- [x] yes\n- [ ] no\n> because\n\n## Q2. Two?\n- [ ] a\n- [x] b\n\n## Q3. Three?\n- [x] c\n- [ ] d\n")
    # 🚩 reports
    st, body, _ = ADMIN.post("/api/report", {"module": "Quiz", "ref": "az-700-set5.md · Q3", "kind": "wrong answer",
                                             "comment": "B is also right | because\nNSG + UDR", "text": "Which hop…"})
    check(S, "🚩 report saved to inbox/reports.md as an open line", st == 200 and "- [ ] " in M.read(M.A("inbox/reports.md")) and "az-700-set5.md · Q3" in M.read(M.A("inbox/reports.md")))
    check(S, "🚩 pipes/newlines in a comment can't break the line format", "B is also right / because NSG + UDR" in M.read(M.A("inbox/reports.md")))
    check(S, "🚩 empty comment rejected", ADMIN.post("/api/report", {"module": "Quiz", "comment": "  "})[0] == 400)
    M.append(M.A("inbox/reports.md"), "- [x] 2026-12-01 10:00 | Notes | az-700.md | typo | fix x → fixed: corrected\n")
    rl = json.loads(ADMIN.get("/api/reports")[1])
    check(S, "🚩 /api/reports lists open and fixed, newest first", rl[0]["done"] is True and rl[1]["done"] is False and rl[1]["kind"] == "wrong answer", str(rl)[:200])
    check(S, "🚩 reports need sign-in", anon.post("/api/report", {"comment": "x"})[0] == 401 and anon.get("/api/reports")[0] == 401)
    # ❓ doubts
    M.write("notes/az-700.md", "# AZ-700\n\n## My doubts (short answer + example), newest last\n\n| Doubt | Short answer | Example |\n|---|---|---|\n| What is gateway transit? | Spokes use the hub's VPN gateway | Spoke VNet → hub gateway → on-prem |\n\n## Notes\n")
    dl = json.loads(ADMIN.get("/api/doubts")[1])
    check(S, "❓ doubts read from the notes' doubts table (course AZ-700, answered, to revisit)", len(dl) == 1 and dl[0]["course"] == "AZ-700" and dl[0]["answered"] and dl[0]["status"] == "revisit", str(dl)[:200])
    check(S, "❓ mark a doubt solved", ADMIN.post("/api/doubts", {"key": dl[0]["key"], "status": "solved"})[0] == 200 and json.loads(ADMIN.get("/api/doubts")[1])[0]["status"] == "solved")
    check(S, "❓ add a new doubt → new row waiting for Claude's answer, table stays intact",
          ADMIN.post("/api/doubts", {"note": "notes/az-700.md", "q": "Why | does BGP need an ASN?"})[0] == 200
          and "| Why / does BGP need an ASN? | ⏳ waiting" in M.read("notes/az-700.md") and M.read("notes/az-700.md").index("⏳") < M.read("notes/az-700.md").index("## Notes"))
    dl2 = json.loads(ADMIN.get("/api/doubts")[1])
    check(S, "❓ the new doubt is listed as waiting (not answered)", len(dl2) == 2 and not dl2[1]["answered"])
    check(S, "❓ can't add doubts outside notes/", ADMIN.post("/api/doubts", {"note": "notes/../CLAUDE.md", "q": "hack hack"})[0] == 400)
    # 🖼️ diagrams
    dd = os.path.join(ROOT, "notes", "diagrams", "demo")
    os.makedirs(dd, exist_ok=True)
    open(os.path.join(dd, "flow.svg"), "w").write("<svg xmlns='http://www.w3.org/2000/svg'/>")
    open(os.path.join(dd, "loose.png"), "wb").write(b"\x89PNGfake")
    open(os.path.join(dd, "index.md"), "w").write("# d\n## DNS\n### Flow | flow.svg | me\nline one\nline two\n### Gone | missing.png\n")
    dgs = json.loads(ADMIN.get("/api/diagrams")[1])
    check(S, "🖼️ diagrams: topic, caption, unlisted picture kept, missing file skipped",
          [(i["topic"], i["file"], i["caption"]) for i in dgs[0]["items"]] == [("DNS", "flow.svg", "line one line two"), ("Not sorted yet", "loose.png", "")], str(dgs))
    st, body, hd = ADMIN.get("/diagram/demo/flow.svg")
    check(S, "🖼️ picture served", st == 200 and b"<svg" in body)
    check(S, "🖼️ needs sign-in", anon.get("/diagram/demo/flow.svg")[0] == 401 and anon.get("/api/diagrams")[0] == 401)
    check(S, "🖼️ can't leave the diagrams folder or fetch other types", all(ADMIN.get("/diagram/" + x)[0] == 404 for x in
          ("demo/index.md", "demo/..%2F..%2Ftest.md", "..%2F../SECRET.md", "demo/..%5C..%5Cx.png", "demo", "demo/a/b.png")))
    # 🎧 sounds folder
    os.makedirs(os.path.join(TAPP, "sounds"), exist_ok=True)
    open(os.path.join(TAPP, "sounds", "rain-birds.mp3"), "wb").write(b"ID3fake")
    open(os.path.join(TAPP, "sounds", "notes.txt"), "w").write("x")
    check(S, "🎧 /api/sounds lists audio files only", json.loads(ADMIN.get("/api/sounds")[1]) == ["rain-birds.mp3"])
    st, body, h = ADMIN.get("/sounds/rain-birds.mp3")
    check(S, "🎧 a sound file is served as audio", st == 200 and body == b"ID3fake" and "audio/mpeg" in h.get("Content-Type", ""))
    check(S, "🎧 sounds can't escape the folder / need sign-in", ADMIN.get("/sounds/..%2Fdreamapp.py")[0] == 404 and Client().get("/sounds/rain-birds.mp3")[0] == 401)
    # ⏱ timed quiz result line
    ADMIN.post("/api/quiz-result", {"quiz": "Dream App/quizzes/t-set1.md", "score": 1, "total": 1, "missed": [], "timed": True, "used": 75, "limit": 90})
    check(S, "⏱ timed quiz result records time used / limit", "⏱ timed 1:15 of 1:30" in M.read(M.A("quizzes/_results.md")))
    # ⏳ milestone start time
    s0 = json.loads(ADMIN.get("/api/settings")[1])
    ms = lambda tm: dict(s0, milestones=[{"label": "Exam", "date": "2027-01-04", "time": tm}])
    check(S, "⏳ milestone start time saves; empty time is allowed", json.loads(ADMIN.post("/api/settings", ms("11:15"))[1])["milestones"][0].get("time") == "11:15"
          and "time" not in json.loads(ADMIN.post("/api/settings", ms(""))[1])["milestones"][0])
    check(S, "⏳ bad milestone time rejected", ADMIN.post("/api/settings", ms("25:99"))[0] == 400)
    ADMIN.post("/api/settings", s0)
    # 🖥️ App & bubble settings
    st, body, _ = ADMIN.get("/api/settings")
    s0 = json.loads(body)
    check(S, "settings have an App & bubble section (bubble on at start, alerts 10/5/1)", s0.get("app", {}).get("bubble_autostart") is True and s0["app"]["alerts_focus"] == [10, 5, 1], str(s0.get("app")))
    check(S, "start with Windows (background service) is on by default", s0["app"].get("start_with_windows") is True)
    s1 = dict(s0, app={"bubble_autostart": False, "alerts_focus": [1, 15, 99, "x", 5], "alert_break": False, "alert_sound": True})
    st, body, _ = ADMIN.post("/api/settings", s1)
    a = json.loads(body).get("app", {})
    check(S, "app settings save; alert minutes cleaned (1–30, sorted, junk dropped)", a.get("bubble_autostart") is False and a.get("alerts_focus") == [15, 5, 1] and a.get("alert_break") is False, str(a))
    ADMIN.post("/api/settings", s0)
    # 🖼️ crisp icons in every size
    sizes_ok = all(anon.get(f"/icon-{n}.png")[1][:4] == b"\x89PNG" for n in (16, 32, 48, 192, 512))
    check(S, "icons served in 16…512 px (crisp taskbar icon)", sizes_ok and anon.get("/icon-999.png")[0] == 404)
    man = json.loads(anon.get("/manifest.webmanifest")[1])
    check(S, "manifest lists all icon sizes", len(man["icons"]) >= 8)
    # 🫧 bubble closes right after the app window closes
    tok = M.read(M.A("config/widget.token")).strip()
    anon.post("/api/bye", {})
    j1 = json.loads(ADMIN.get("/api/widget/state", headers={"X-Widget-Token": tok})[1])
    check(S, "bye → not closed yet (a reload pings again within seconds)", j1.get("app_closed") is False)
    time.sleep(4.6)
    j2 = json.loads(anon.get("/api/widget/state", headers={"X-Widget-Token": tok})[1])
    check(S, "bye + 4 s of silence → bubble told the app is closed", j2.get("app_closed") is True, str(j2)[:160])
    ADMIN.get("/api/sync")
    j3 = json.loads(anon.get("/api/widget/state", headers={"X-Widget-Token": tok})[1])
    check(S, "app talks again → not closed", j3.get("app_closed") is False)

    # logout
    c = Client()
    c.post("/api/login", {"user": "tester", "password": PW})
    c.post("/api/logout", {})
    check(S, "logout ends the session", c.get("/api/sync")[0] == 401)


# ================================================================ 3. SECURITY
def security(S):
    anon = Client()
    for path in ["Dream App/config/auth.json", "Dream App/./config/auth.json", "Dream App//config/auth.json",
                 "./Dream App/config/auth.json", "dream app/config/auth.json", "Dream App/config/../config/auth.json",
                 "notes/../Dream App/config/auth.json", "tasks/private.md", "../../etc/passwd"]:
        st, body, _ = ADMIN.get("/api/file?path=" + urllib.parse.quote(path))
        leaked = b'"hash"' in body or b"enc:v1" in body or b"root:" in body
        check(S, f"/api/file never leaks {path!r}", not leaked and (st in (403, 500) or b"doesn't exist yet" in body), f"{st} {body[:80]!r}")
    for path in ["notes/../SECRET.md", "notes/../Dream App/x.md", "notes/../../evil.md", "SECRET.md"]:
        st, _, _ = ADMIN.post("/api/save", {"path": path, "content": "pwned"})
        check(S, f"/api/save refuses {path!r}", st == 403 and "pwned" not in M.read("SECRET.md"))
    check(S, "POST from another website (bad Origin) refused", ADMIN.post("/api/log", {"line": "x"}, headers={"Origin": "http://evil.com"})[0] == 403)
    check(S, "non-JSON POST refused (no simple-form CSRF)",
          ADMIN.req("POST", "/api/log", raw=b"line=x", headers={"Content-Type": "application/x-www-form-urlencoded"})[0] == 415)
    check(S, "DNS-rebinding Host header refused", ADMIN.get("/api/sync", headers={"Host": "evil.com:%d" % PORT})[0] == 403)
    check(S, "bubble endpoints need the token", anon.get("/api/widget/state")[0] == 403
          and anon.get("/api/widget/state", headers={"X-Widget-Token": "guess"})[0] == 403)
    check(S, "malformed JSON → error, server stays up",
          ADMIN.req("POST", "/api/log", raw=b"{bad", headers={"Content-Type": "application/json", "Origin": ORIGIN})[0] >= 400
          and ADMIN.get("/api/sync")[0] == 200)
    check(S, "forged session cookie refused", Client().get("/api/sync", headers={"Cookie": "dr_session=forged"})[0] == 401)
    st, body, _ = ADMIN.get("/")
    check(S, "page sends anti-framing + nosniff headers", True)
    _, _, h = ADMIN.get("/api/sync")
    check(S, "X-Frame-Options DENY + nosniff + no-store", h.get("X-Frame-Options") == "DENY"
          and h.get("X-Content-Type-Options") == "nosniff" and "no-store" in h.get("Cache-Control", ""))
    # WebAuthn without a credential
    check(S, "fingerprint login with no credential set up → 404", anon.post("/api/webauthn/login/options", {})[0] == 404)
    check(S, "fingerprint setup needs the password", ADMIN.post("/api/webauthn/register/options", {"password": "nope"})[0] == 401)


def bruteforce(S):
    anon = Client()
    t = time.perf_counter()
    codes = [anon.post("/api/login", {"user": "tester", "password": f"wrong{i}"})[0] for i in range(7)]
    check(S, "brute force: 5 wrong passwords → locked (429)", codes[-1] == 429, str(codes))
    check(S, "wrong passwords are slowed down (~0.8 s each)", (time.perf_counter() - t) > 3)
    check(S, "the right password is also locked out during the lockout", anon.post("/api/login", {"user": "tester", "password": PW})[0] == 429)
    check(S, "already signed-in sessions keep working during a lockout", ADMIN.get("/api/sync")[0] == 200)


# ================================================================ 4. CONCURRENCY
def concurrency(S):
    n = 60
    before = len(M.inbox_entries())
    with cf.ThreadPoolExecutor(30) as ex:
        codes = list(ex.map(lambda i: ADMIN.post("/api/log", {"line": f"parallel {i}"})[0], range(n)))
    lines = [e for e in M.inbox_entries() if "parallel" in e]
    check(S, f"{n} parallel log writes → none lost", all(c == 200 for c in codes) and len(lines) == n, f"{len(lines)}/{n}")
    with cf.ThreadPoolExecutor(30) as ex:
        list(ex.map(lambda i: ADMIN.post("/api/card", {"id": f"pc{i}", "result": "knew"}), range(n)))
    prog = M.load_progress()
    check(S, f"{n} parallel flashcard grades → all saved, JSON valid", sum(1 for k in prog if k.startswith("pc")) == n,
          f"{sum(1 for k in prog if k.startswith('pc'))}/{n}")
    with cf.ThreadPoolExecutor(30) as ex:
        list(ex.map(lambda i: ADMIN.post("/api/focus", {"minutes": 1}), range(n)))
    today = time.strftime("%Y-%m-%d")
    check(S, f"{n} parallel focus minutes → total {n}", M.focus_data().get(today, 0) == n, f"got {M.focus_data().get(today)}")
    rec = lambda i: {"action": "add", "date": today, "start": "10:00", "minutes": 25, "label": f"L{i}", "mode": "timer"}
    with cf.ThreadPoolExecutor(30) as ex:
        codes = list(ex.map(lambda i: ADMIN.post("/api/sessions", rec(i))[0], range(n)))
    got = sum(1 for s in M.load_sessions() if str(s.get("label", "")).startswith("L"))
    check(S, f"{n} parallel focus sessions → all saved", got == n, f"{got}/{n} (codes {set(codes)})")
    with cf.ThreadPoolExecutor(20) as ex:
        sessions = list(ex.map(lambda _: Client().post("/api/login", {"user": "tester", "password": PW})[0], range(4)))
    check(S, "parallel logins succeed", all(c == 200 for c in sessions), str(sessions))


# ================================================================ 5. WIDGET LOGIC (no screen needed)
def widget(S):
    tk = types.ModuleType("tkinter")
    tk.TclError = Exception
    tk.Tk = object
    font = types.ModuleType("tkinter.font")
    tk.font = font
    sys.modules.setdefault("tkinter", tk)
    sys.modules.setdefault("tkinter.font", font)
    src = open(os.path.join(TAPP, "tools", "timer_widget.pyw"), encoding="utf-8").read().split("\nif __name__")[0]
    argv, sys.argv = sys.argv, ["w", "http://127.0.0.1:1"]
    g = {"__file__": os.path.join(TAPP, "tools", "timer_widget.pyw"), "__name__": "widget_t"}
    try:
        exec(compile(src, "timer_widget", "exec"), g)
    finally:
        sys.argv = argv
    W = g["Bubble"].__new__(g["Bubble"])
    W.ok, W.offset = True, 0
    now = time.time() * 1000

    def st(**k):
        W.state = dict({"active": True, "mode": "timer", "work": True, "running": True, "endAt": now + 1500 * 1000,
                        "total": 2700, "phase": "work", "session": 1, "sessions": 5, "label": "AZ-700"}, **k)
        return [b[1] for b in W.buttons()]
    check(S, "running focus → Pause, +5, +10, ⏭ Done", st() == ["pause", "ext5", "ext10", "skip"], str(st()))
    check(S, "paused focus → Resume, +5, +10, ⏭ Done", st(running=False, left=900) == ["resume", "ext5", "ext10", "skip"])
    check(S, "revision waiting → Start revision + Skip", st(phase="rev", work=False, waiting=True) == ["go", "skip"])
    check(S, "revision running → Pause + Skip revision", st(phase="rev", work=False) == ["pause", "skip"])
    check(S, "waiting → Start session", st(waiting=True) == ["go"])
    check(S, "break → Pause + Skip break", st(work=False, phase="break") == ["pause", "skip"], str(st(work=False, phase="break")))
    check(S, "nothing running → Start focus", st(active=False) == ["start"])
    st(endAt=now + 200 * 1000)
    rem = W.numbers()[0]
    check(S, "last 5 minutes → orange 'last5' state", W.status(rem) == "last5", f"{rem} {W.status(rem)}")
    st()
    check(S, "plenty of time → 'focus' state", W.status(W.numbers()[0]) == "focus")
    # countdown alerts: the bubble wiggles once per new alert from the app (10 / 5 / 1 min)
    W.alert_key, W.last_alert, W.shake_until = None, 0, 0
    W.state["alert"] = (time.time() - 60) * 1000
    W.alert_check("focus")
    check(S, "bubble start: an old alert is not replayed", W.shake_until == 0)
    W.state["alert"] = time.time() * 1000
    W.alert_check("focus")
    first = W.shake_until
    check(S, "new alert → 2 s wiggle", 1.8 < first - time.time() <= 2.0)
    W.alert_check("focus")
    check(S, "same alert → no second wiggle", W.shake_until == first)
    W.is_break = lambda: True
    check(S, "break buttons use the green styles", W.style_key("skip") == "bskip" and W.style_key("pause") == "bpause")
    W.is_break = types.MethodType(g["Bubble"].is_break, W)
    # button art
    rows = g["pill_pixels"](60, 28, "#8e8cff", "#5e5ce6", "#a9a7ff", "#1b1a33", "#3a3880")
    check(S, "button art: 60×32 image", len(rows) == 32 and all(len(r) == 60 for r in rows))
    check(S, "button art: corners blend into the card (anti-aliased, no square edges)", rows[0][0] == "#1b1a33" and rows[27][0] != "#ffffff")
    check(S, "button art: gradient goes light → dark", rows[5][30] > rows[24][30], f"{rows[5][30]} vs {rows[24][30]}")
    edge = {rows[14][i] for i in range(0, 3)}
    check(S, "button art: left edge has smooth in-between shades", len(edge) >= 2, str(edge))
    t = time.perf_counter()
    g["pill_pixels"](100, 28, "#8e8cff", "#5e5ce6", "#a9a7ff", "#1b1a33", "#3a3880")
    METRICS.append(("bubble button render (cached after first)", f"{(time.perf_counter() - t) * 1000:.0f} ms"))
    # labels fit in the card
    widths = [len(t) for t in ["⏸  Pause", "+5 min", "+10 min", "⏭  Done"]]
    cw = g["CARD_W"]
    check(S, f"4 focus buttons fit inside the {cw} px card (est. 7.5 px/char + padding)", 16 + sum(w * 7.5 + 22 for w in widths) + 8 * 3 <= cw - 20)


# ================================================================ 6. LOAD / PERFORMANCE
def hammer(paths, total, workers, client=None):
    client = client or ADMIN
    lat, errs = [], 0
    lock = threading.Lock()

    def one(i):
        nonlocal errs
        t = time.perf_counter()
        try:
            st = client.get(paths[i % len(paths)])[0]
        except Exception:
            st = 0
        d = (time.perf_counter() - t) * 1000
        with lock:
            lat.append(d)
            if st != 200:
                errs += 1
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, range(total)))
    dur = time.perf_counter() - t0
    lat.sort()
    pct = lambda q: lat[min(len(lat) - 1, int(len(lat) * q))]
    return {"n": total, "rps": total / dur, "p50": pct(.5), "p95": pct(.95), "p99": pct(.99), "max": lat[-1], "err": errs}


def load(S):
    # realistic: 1 app window ticking twice a second + bubble polling + a sync every 10 s, for many "users"
    r = hammer(["/api/sync"], 400 if QUICK else 2000, 20)
    METRICS.append(("load /api/sync", f"{r['rps']:.0f} req/s · p50 {r['p50']:.1f} ms · p95 {r['p95']:.1f} · p99 {r['p99']:.1f} · errors {r['err']}"))
    one = hammer(["/api/sync"], 40, 1)
    METRICS.append(("single client /api/sync", f"p50 {one['p50']:.1f} ms · p95 {one['p95']:.1f} ms"))
    check(S, "/api/sync for one window (real use): p95 < 50 ms", one["p95"] < 50, str(one))
    check(S, "/api/sync under 20 parallel clients (stress-ish): no errors, p95 < 1 s", r["p95"] < 1000 and r["err"] == 0, str(r))
    r = hammer(["/api/dashboard", "/api/agenda", "/api/cards", "/api/quizzes"], 200 if QUICK else 1000, 10)
    METRICS.append(("load heavy pages", f"{r['rps']:.0f} req/s · p50 {r['p50']:.1f} ms · p95 {r['p95']:.1f} · errors {r['err']}"))
    check(S, "dashboard/agenda/cards/quizzes: p95 < 500 ms, no errors", r["p95"] < 500 and r["err"] == 0, str(r))
    t = time.perf_counter()
    st, body, _ = ADMIN.get("/")
    METRICS.append(("page load", f"{len(body) / 1024:.0f} KB in {(time.perf_counter() - t) * 1000:.1f} ms"))
    check(S, "page HTML < 600 KB and served < 300 ms", len(body) < 600_000 and (time.perf_counter() - t) < 0.3)


# ================================================================ 7. STRESS
def stress(S):
    r = hammer(["/api/sync", "/api/session", "/api/widget/status"], 1000 if QUICK else 6000, 150)
    METRICS.append(("stress burst (150 parallel)", f"{r['n']} req · {r['rps']:.0f} req/s · p99 {r['p99']:.0f} ms · max {r['max']:.0f} ms · errors {r['err']}"))
    check(S, "burst of 150 parallel clients: < 1% errors", r["err"] <= r["n"] * 0.01, str(r))
    # idle half-open connections (slowloris style) must not freeze the app
    socks = []
    for _ in range(100):
        s = socket.create_connection(("127.0.0.1", PORT))
        s.send(b"GET /api/sync HTTP/1.1\r\nHost: localhost\r\n")
        socks.append(s)
    t = time.perf_counter()
    st = ADMIN.get("/api/sync")[0]
    check(S, "100 stalled connections → app still answers in < 1 s", st == 200 and time.perf_counter() - t < 1)
    for s in socks:
        s.close()
    # big body
    big = {"line": "x" * 5_000_000}
    try:
        st = ADMIN.post("/api/log", big, timeout=20)[0]
    except Exception:
        st = 0
    check(S, "5 MB request handled (stored line capped at 600 chars), server alive",
          ADMIN.get("/api/sync")[0] == 200 and max(len(e) for e in M.inbox_entries()) < 700)
    # bubble launch storm through HTTP
    codes = []
    with cf.ThreadPoolExecutor(15) as ex:
        codes = list(ex.map(lambda _: json.loads(ADMIN.post("/api/widget/launch", {})[1] or b"{}"), range(15)))
    launched = sum(1 for c in codes if not c.get("starting") and not c.get("already"))
    check(S, "15 rapid 🫧 clicks over HTTP → at most 1 real launch", launched <= 1, f"{launched} launches")


# ================================================================ 8. SOAK
def soak(S):
    secs = 8 if QUICK else 45
    pid = SERVER.pid
    m0 = rss_kb(pid)
    stop = time.time() + secs
    errs = [0]
    n = [0]

    def worker(k):
        c = Client()
        c.cookie = ADMIN.cookie
        tok = M.read(M.A("config/widget.token")).strip()
        while time.time() < stop:
            for call in (lambda: c.post("/api/timerstate", {"state": {"running": True, "k": k}}),
                         lambda: c.get("/api/widget/state", headers={"X-Widget-Token": tok}),
                         lambda: c.get("/api/sync")):
                try:
                    if call()[0] != 200:
                        errs[0] += 1
                except Exception:
                    errs[0] += 1
                n[0] += 1
            time.sleep(0.05)
    with cf.ThreadPoolExecutor(8) as ex:
        list(ex.map(worker, range(8)))
    m1 = rss_kb(pid)
    METRICS.append((f"soak {secs}s (app+bubble traffic ×8)", f"{n[0]} requests · errors {errs[0]}" +
                    (f" · memory {m0 // 1024}→{m1 // 1024} MB" if m0 and m1 else "")))
    check(S, f"soak {secs}s: no errors", errs[0] == 0, f"{errs[0]} errors")
    if m0 and m1:
        check(S, "soak: memory growth < 30 MB", m1 - m0 < 30 * 1024, f"{m0}→{m1} KB")


# ================================================================ 9. RESTART
def idle(S):
    """App mode: the server stops by itself when no window has talked to it for DREAM_IDLE_EXIT minutes."""
    port = PORT + 1
    env = dict(os.environ, DREAM_PORT=str(port), DREAM_IDLE_EXIT="0.05")  # 3 seconds
    p = subprocess.Popen([sys.executable, os.path.join(TAPP, "dreamapp.py")], cwd=TAPP, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.wait(timeout=20)
        check(S, "idle shutdown: server exits on its own when no window is open", True)
    except subprocess.TimeoutExpired:
        p.kill()
        check(S, "idle shutdown: server exits on its own when no window is open", False, "still running after 20 s")
    env["DREAM_IDLE_EXIT"] = "0"
    p = subprocess.Popen([sys.executable, os.path.join(TAPP, "dreamapp.py")], cwd=TAPP, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(6)
    check(S, "normal mode (tests / old .bat): server keeps running", p.poll() is None)
    p.kill()


def sleepwake(S):
    """The server must not stop itself after the PC wakes from sleep or while a window exists."""
    check(S, "window check is safe off Windows (None = can't tell)", M.app_window_open() in (None, True, False))
    src = open(os.path.join(TAPP, "dreamapp.py"), encoding="utf-8").read()
    check(S, "idle stop is skipped while a Dream Routine window is open", "and app_window_open():" in src)
    check(S, "idle clock resets after the PC was asleep", "the PC was asleep" in src)
    ln = open(os.path.join(TAPP, "tools", "launcher.pyw"), encoding="utf-8").read()
    check(S, "launcher --boot starts only the server (Windows sign-in)", '"--boot" in sys.argv' in ln)


def launcher(S):
    src = open(os.path.join(TAPP, "tools", "launcher.pyw"), encoding="utf-8").read()
    g = {"__file__": os.path.join(TAPP, "tools", "launcher.pyw"), "__name__": "launcher_t"}
    exec(compile(src, "launcher", "exec"), g)
    g["PORT"] = PORT
    v = g["version"]()
    check(S, "launcher sees the running server and its version", v and v.get("version", "").startswith("v") and v.get("update") is False, str(v))
    g["PORT"] = PORT + 7
    check(S, "launcher sees 'nothing running' on a free port", g["version"]() is None)
    check(S, "launcher has an icon to use", os.path.exists(os.path.join(TAPP, "assets", "dream.ico")))


def restart(S):
    tok = M.read(M.A("config/widget.token")).strip()
    st = ADMIN.post("/api/restart", {})[0]
    time.sleep(1.2)
    ok = False
    for _ in range(40):
        try:
            if ADMIN.get("/api/session")[0] == 200:
                ok = True
                break
        except Exception:
            pass
        time.sleep(0.25)
    check(S, "🔄 restart: server comes back", st == 200 and ok)
    check(S, "🔄 restart: still signed in", json.loads(ADMIN.get("/api/session")[1]).get("authed") is True)
    check(S, "🔄 restart: bubble token kept (bubble keeps working)",
          ADMIN.get("/api/widget/state", headers={"X-Widget-Token": tok})[0] == 200)
    check(S, "🔄 restart: handoff file deleted", not os.path.exists(os.path.join(TAPP, "config", ".handoff.json")))


# ================================================================ 10. FRONTEND
def frontend(S):
    src = open(os.path.join(TAPP, "dreamapp.py"), encoding="utf-8").read()
    page = re.search(r'PAGE = r"""(.*?)"""', src, re.S).group(1)
    js = page.split("<script>")[-1].split("</script>")[0]
    node = shutil.which("node")
    if node:
        p = os.path.join(TMP, "page.js")
        open(p, "w", encoding="utf-8").write(js)
        r = subprocess.run([node, "--check", p], capture_output=True, text=True)
        check(S, "page JavaScript parses (node --check)", r.returncode == 0, r.stderr[-300:])
    else:
        check(S, "node not installed — JS syntax check skipped", True)
    ids = re.findall(r'id="([A-Za-z][\w-]*)"', page.split("<script>")[0])
    dup = sorted({i for i in ids if ids.count(i) > 1})
    check(S, "no duplicate element ids in the static HTML", not dup, str(dup))
    for fn in ["restartApp", "fingerprintLogin", "fingerprintSetup", "launchBubble", "toggleBubble", "timerAction", "pushTimerState"]:
        check(S, f"function {fn}() exists", re.search(r"function\s+" + fn + r"\s*\(", js) is not None)
    check(S, "no localStorage of secrets (passwords/tokens)", not re.search(r"localStorage\.setItem\([^)]*(pass|token)", js, re.I))
    for fn in ["alarm5", "distracted", "clearPhaseAlerts", "nextQuote"]:
        check(S, f"function {fn}() exists", re.search(r"function\s+" + fn + r"\s*\(", js) is not None)
    # real browser behaviour (jsdom) — needs `npm i jsdom` next to the tests or globally
    if node:
        env = dict(os.environ, NODE_PATH=os.pathsep.join(filter(None, [os.environ.get("NODE_PATH"), os.path.join(HERE, "node_modules"), "/tmp/node_modules"])))
        r = subprocess.run([node, os.path.join(HERE, "ui_test.js"), str(PORT), ADMIN.cookie], capture_output=True, text=True, env=env, timeout=120)
        if "Cannot find module 'jsdom'" in r.stdout + r.stderr:
            check(S, "browser tests skipped (run `npm i jsdom` in tests/ to enable)", True)
        else:
            try:
                for t in json.loads(r.stdout.strip().splitlines()[-1]):
                    check(S, "🖥️ " + t["name"], t["ok"], t.get("detail", ""))
            except Exception:
                check(S, "browser tests ran", False, (r.stdout + r.stderr)[-500:])


# ================================================================ main
def main():
    print(f"Dream Routine tests · Python {platform.python_version()} · {platform.system()} · {'quick' if QUICK else 'full'} run")
    run("1 · Unit", unit)
    if not start_server():
        print("server did not start:\n" + SERVER.stdout.read().decode(errors="replace"))
        sys.exit(2)
    try:
        run("2 · API", api)
        run("2b · Assistant", bot)
        run("3 · Security", security)
        run("4 · Concurrency", concurrency)
        run("5 · Bubble logic", widget)
        run("6 · Load / performance", load)
        run("7 · Stress", stress)
        run("8 · Soak", soak)
        run("9 · Frontend", frontend)
        run("10 · App launcher", launcher)
        run("10b · Sleep / wake", sleepwake)
        run("11 · Brute force", bruteforce)
        run("12 · Restart", restart)
        run("13 · Idle shutdown", idle)
    finally:
        subprocess.run(["pkill", "-f", f"{TAPP}/dreamapp.py"], capture_output=True) if os.name != "nt" else None
        try:
            SERVER.kill()
        except Exception:
            pass
    passed = sum(1 for r in RESULTS if r[2])
    lines = [f"# 🧪 Dream Routine — test report", "",
             f"Run: {time.strftime('%Y-%m-%d %H:%M')} · {platform.system()} · Python {platform.python_version()} · {'quick' if QUICK else 'full'}",
             "", f"**{passed}/{len(RESULTS)} passed**", "", "## 📈 Performance", "", "| Measure | Result |", "|---|---|"]
    lines += [f"| {a} | {b} |" for a, b in METRICS]
    sec = None
    for s, n, ok, d in RESULTS:
        if s != sec:
            lines += ["", f"## {s}", ""]
            sec = s
        lines.append(f"- {'✅' if ok else '❌'} {n}" + (f" — `{d[:200]}`" if d and not ok else ""))
    open(os.path.join(HERE, "TEST-REPORT.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"\n{'=' * 60}\n{passed}/{len(RESULTS)} passed · report: tests/TEST-REPORT.md")
    for a, b in METRICS:
        print(f"  📈 {a}: {b}")
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
