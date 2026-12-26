#!/usr/bin/env python3
"""Dream Routine app v2 — local desktop dashboard over the Dream Routine markdown files.

Run:   python dreamapp.py   ->  http://localhost:8788
       (or double-click "Start Dream App.bat" in this folder: opens as a desktop window)

- Local sign-in (first run creates the admin account; password stored as salted PBKDF2 hash
  in config/auth.json — delete that file to reset).
- Auto-sync every N seconds (Settings): detects file changes, refreshes views, checks the
  routine schedule + reminders and fires desktop notifications.
- Everything editable lives in config/settings.json (Settings page) — nothing hard-coded.
- Reads/writes the SAME files Claude uses, so the app and Claude desktop never drift apart.
Stdlib only.
"""
import datetime
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import threading
import time
import urllib.parse

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)            # the Dream Routine folder
APP_REL = os.path.basename(APP_DIR)        # "Dream App"
PORT = int(os.environ.get("DREAM_PORT", "8788"))  # tests run a copy on another port
ALLOWED_ORIGINS = {f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"}
ALLOWED_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
INTERVAL = {1: 0, 2: 1, 3: 3, 4: 7, 5: 14}  # Leitner box -> days until next review
SESSION_TTL = 12 * 3600
PBKDF2_ITER = 200_000
INBOX_HEADER = "# Log inbox — app-written; the nightly nudge files these into 06 and clears them\n\n"
DAY_SPECS = {"daily", "weekdays", "weekends", "sun", "mon", "tue", "wed", "thu", "fri", "sat"}

DEFAULT_SETTINGS = {
    "name": "Friend",
    "theme": "dark",                      # dark | light | system
    "accent": "#0a84ff",
    "accent2": "#5e5ce6",
    "refresh_seconds": 10,
    "notifications": True,
    "targets": {"weekday": 1.5, "sat": 3, "sun": 2},
    "timer": {"work": 45, "sessions": 5, "break": 5, "long_every": 3, "long_break": 30, "revision": 0,
              "labels": ["Study", "DSA", "Reading"], "sound": True},
    "milestones": [
        {"label": "Cloud Fundamentals exam (example, edit in Settings)", "date": "2027-03-31"},
    ],
    "app": {"start_with_windows": True, "bubble_autostart": True, "mini_timer": False, "bot": True, "bot_model": "default", "alerts_focus": [10, 5, 1], "alert_break": True, "alert_sound": True},
    "reminders": [
        {"label": "Log your day", "time": "21:20", "days": "daily"},
        {"label": "Sunday weekly review", "time": "18:00", "days": "sun"},
    ],
}


def A(p):
    return f"{APP_REL}/{p}"


# ---------------- file helpers (every path confined to the Dream Routine folder) ----------------
def safe(rel):
    root = os.path.realpath(ROOT)
    full = os.path.realpath(os.path.join(ROOT, rel))
    if not (full == root or full.startswith(root + os.sep)):
        raise ValueError("path outside Dream Routine folder")
    return full


def read(rel, default=""):
    try:
        with open(safe(rel), encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return default


def write(rel, text):
    full = safe(rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def append(rel, text):
    full = safe(rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


def norm_rel(rel):
    """'notes/../x' → 'x'; None when the path leaves the folder or is absolute."""
    import posixpath
    rel = str(rel).replace("\\", "/")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return None
    n = posixpath.normpath(rel)
    return None if n == ".." or n.startswith("../") or n == "." else n


def writable(rel):
    n = norm_rel(rel)
    if not n:
        return False
    low = n.lower()  # Windows paths are case-insensitive
    if low.startswith(APP_REL.lower() + "/config/") or low == "tasks/private.md":
        return False
    return os.path.basename(n) == "FINDINGS.md" or (low.startswith("notes/") and low.endswith(".md"))


def locked_path(rel):
    """Files the app must never serve: sign-in data, bubble token, fingerprint keys, private tasks, lab solutions."""
    try:
        full = os.path.normcase(safe(rel))
    except ValueError:
        return True
    cfg = os.path.normcase(os.path.realpath(os.path.join(APP_DIR, "config")))
    priv = os.path.normcase(os.path.realpath(os.path.join(ROOT, "tasks", "private.md")))
    parts = full.replace("\\", "/").split("/")
    return full == cfg or full.startswith(cfg + os.sep) or full == priv or "solutions" in parts


def _md_table_rows(lines, start):
    """Parse a markdown table beginning at/after `start`; returns (header, rows)."""
    i = start
    while i < len(lines) and not lines[i].lstrip().startswith("|"):
        i += 1
    header, rows = [], []
    while i < len(lines) and lines[i].lstrip().startswith("|"):
        cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
        if not header:
            header = [c.lower() for c in cells]
        elif not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            rows.append(cells)
        i += 1
    return header, rows


def today_agenda(date_str=None):
    """Today's rows from the newest week in 06-Weekly-Log.md.
    1) a '### 📅 Plan — Tue Dec 1' table written by the nightly nudge, else
    2) rows of the week's schedule table whose Time cell names today (or 'daily'/'weekdays'/weekend)."""
    d = datetime.date.fromisoformat(date_str) if date_str else datetime.date.today()
    mon, dow = d.strftime("%b"), d.strftime("%a")
    day_re = re.compile(rf"\b{mon}\w*\.?\s+{d.day}\b(?!\d)", re.I)
    text = read("06-Weekly-Log.md")
    parts = re.split(r"(?m)^## Week ", text)
    if len(parts) < 2:
        return {"date": d.isoformat(), "source": "", "rows": []}
    lines = ("## Week " + parts[1]).splitlines()

    def pack(h, cells):
        g = lambda *names: next((cells[i] for i, x in enumerate(h) if any(n in x for n in names) and i < len(cells)), "")
        return {"p": g("p"), "time": g("time", "when"), "plan": g("plan", "task", "block"), "how": g("how", "detail")}

    checks = ag_load().get(d.isoformat(), {})

    def tick(rows):
        for r in rows:
            r["key"] = ag_key(r["plan"] + "|" + r["time"])
            c = checks.get(r["key"], {})
            r["done"], r["remark"] = c.get("done", []), c.get("remark", "")
        return rows

    for i, ln in enumerate(lines):
        if ln.startswith("#") and "plan" in ln.lower() and day_re.search(ln):
            h, rows = _md_table_rows(lines, i + 1)
            if rows:
                return {"date": d.isoformat(), "source": "nudge", "title": ln.lstrip("# ").strip(),
                        "rows": tick([pack(h, r) for r in rows])}
    out = []
    weekend = d.weekday() >= 5
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("|") and (i == 0 or not lines[i - 1].lstrip().startswith("|")):
            h, rows = _md_table_rows(lines, i)
            if not any("time" in x for x in h):
                continue
            for r in rows:
                row = pack(h, r)
                t = row["time"].lower()
                hit = day_re.search(row["time"]) or re.search(rf"\b{dow}\b", row["time"], re.I) and not re.search(r"\b[a-z]{3}\s+\d{1,2}\b", t)
                hit = hit or "daily" in t or (not weekend and "weekday" in t) or (weekend and "weekend" in t)
                if hit:
                    out.append(row)
    return {"date": d.isoformat(), "source": "week", "rows": tick(out)}


# ✅ agenda ticks + remarks (his ask, Dec 7): data/agenda-checks.json = {date: {rowKey: {plan, done:[step idx], remark, at}}}
AG_REL = A("data/agenda-checks.json")


def ag_key(plan):
    return hashlib.sha1(str(plan).strip().encode("utf-8")).hexdigest()[:8]


def ag_load():
    try:
        v = json.loads(read(AG_REL, "{}") or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def ag_update(b):
    date = str(b.get("date", ""))
    datetime.date.fromisoformat(date)
    key = str(b.get("key", ""))
    if not re.match(r"^[0-9a-f]{8}$", key):
        raise ValueError("bad row key")
    d = ag_load()
    day = d.setdefault(date, {})
    row = day.setdefault(key, {"plan": "", "done": [], "remark": ""})
    row["plan"] = str(b.get("plan", row.get("plan", "")))[:300]
    if "steps" in b:
        row["steps"] = max(0, min(60, int(b["steps"])))
    if "step" in b:
        step, done = int(b["step"]), bool(b.get("done"))
        if not 0 <= step < 60:
            raise ValueError("bad step")
        cur = set(row.get("done", []))
        (cur.add if done else cur.discard)(step)
        row["done"] = sorted(cur)
    if "remark" in b:
        row["remark"] = str(b["remark"]).strip()[:500]
    row["at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    for old in sorted(d)[:-120]:  # keep ~4 months
        d.pop(old, None)
    write(AG_REL, json.dumps(d, indent=1, ensure_ascii=False))
    return row


# 🚩 reports (his ask, Dec 15): "this question/answer/page is wrong or unclear" → inbox/reports.md, Claude fixes them
REPORTS_REL = A("inbox/reports.md")
REPORTS_HEAD = ("# 🚩 Reports — app-written; Claude checks these every session, fixes the item, then ticks it\n"
                "# - [ ] date time | module | where | kind | comment      → fixed: - [x] … → fixed: what changed\n\n")
REPORT_KINDS = {"wrong answer", "unclear", "typo", "missing", "bug", "idea", "other"}


def clean1(x, n):
    return re.sub(r"\s+", " ", str(x or "")).replace("|", "/").strip()[:n]


def add_report(b):
    comment = clean1(b.get("comment"), 600)
    if not comment:
        raise ValueError("write a short comment")
    kind = b.get("kind") if b.get("kind") in REPORT_KINDS else "other"
    line = (f"- [ ] {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} | {clean1(b.get('module'), 30) or 'app'} | "
            f"{clean1(b.get('ref'), 200) or '-'} | {kind} | {comment}")
    if b.get("text"):
        line += f" — item: \"{clean1(b.get('text'), 240)}\""
    if not read(REPORTS_REL):
        write(REPORTS_REL, REPORTS_HEAD)
    append(REPORTS_REL, line + "\n")
    return line


def list_reports():
    out = []
    for ln in read(REPORTS_REL).splitlines():
        m = re.match(r"^- \[( |x|X)\] (.+)$", ln)
        if m:
            parts = [x.strip() for x in m.group(2).split(" | ")]
            out.append({"done": m.group(1) != " ", "when": parts[0] if parts else "", "module": parts[1] if len(parts) > 1 else "",
                        "ref": parts[2] if len(parts) > 2 else "", "kind": parts[3] if len(parts) > 3 else "",
                        "comment": " | ".join(parts[4:]) if len(parts) > 4 else ""})
    return out[::-1]


# ❓ doubts (his ask, Dec 16): rows of every "## My doubts" table in notes/*.md + his revisit status in data/doubts.json
DOUBTS_REL = A("data/doubts.json")


def doubt_key(note, q):
    return hashlib.sha1((note + "|" + re.sub(r"\s+", " ", q).strip()).encode("utf-8")).hexdigest()[:10]


def list_doubts():
    try:
        st = json.loads(read(DOUBTS_REL, "{}") or "{}")
    except Exception:
        st = {}
    out = []
    for rel in md_files("notes"):
        lines = read(rel).splitlines()
        for i, ln in enumerate(lines):
            if ln.startswith("#") and "doubt" in ln.lower():
                h, rows = _md_table_rows(lines, i + 1)
                for r in rows:
                    q = r[0].strip() if r else ""
                    if not q:
                        continue
                    k = doubt_key(rel, q)
                    ans = r[1].strip() if len(r) > 1 else ""
                    out.append({"key": k, "note": rel, "course": os.path.basename(rel)[:-3].split("-mind")[0].upper(),
                                "q": q, "a": ans, "ex": r[2].strip() if len(r) > 2 else "",
                                "answered": bool(ans) and not ans.startswith("⏳"), **st.get(k, {"status": "revisit"})})
                break
    return out


def doubt_set(b):
    k = str(b.get("key", ""))
    if not re.match(r"^[0-9a-f]{10}$", k):
        raise ValueError("bad key")
    status = b.get("status") if b.get("status") in ("revisit", "solved") else "revisit"
    try:
        st = json.loads(read(DOUBTS_REL, "{}") or "{}")
    except Exception:
        st = {}
    cur = st.get(k, {})
    st[k] = {"status": status, "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
             "reviews": int(cur.get("reviews", 0)) + 1}
    write(DOUBTS_REL, json.dumps(st, indent=1))
    return st[k]


def doubt_add(b):
    """Add a new doubt as a row in the note's doubts table, answer = ⏳ (Claude answers it next session)."""
    rel = str(b.get("note", "notes/az-700.md")).replace("\\", "/")
    if not (rel.startswith("notes/") and rel.endswith(".md") and writable(rel)):
        raise ValueError("pick a notes file")
    q = re.sub(r"\s+", " ", str(b.get("q", ""))).replace("|", "/").strip()[:300]
    if len(q) < 5:
        raise ValueError("write the doubt (a few words at least)")
    lines = read(rel).splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("#") and "doubt" in ln.lower():
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("|"):
                j += 1
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            lines.insert(j, f"| {q} | ⏳ waiting for Claude's answer | |")
            break
    else:
        lines += ["", "## My doubts (short answer + example), newest last", "", "| Doubt | Short answer | Example |", "|---|---|---|",
                  f"| {q} | ⏳ waiting for Claude's answer | |"]
    write(rel, "\n".join(lines) + "\n")
    return {"ok": True}


def parse_tips():
    """Dream App/tips/tips.md -> [{"name": section, "tips": [...]}]. Missing file -> []."""
    path = os.path.join(APP_DIR, "tips", "tips.md")
    if not os.path.exists(path):
        return []
    secs, cur = [], None
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.rstrip()
            if ln.startswith("## "):
                cur = {"name": ln[3:].strip(), "tips": []}
                secs.append(cur)
            elif ln.startswith("- ") and cur is not None:
                cur["tips"].append(ln[2:].strip())
    return [s for s in secs if s["tips"]]


def md_files(folder):
    d = os.path.join(ROOT, folder)
    if not os.path.isdir(d):
        return []
    return [f"{folder}/{f}" for f in sorted(os.listdir(d)) if f.endswith(".md") and not f.startswith("_")]


# ---------------- diagrams (notes/diagrams/<deck>/: pictures + index.md with captions) ----------------
DIAG = "notes/diagrams"
DIAG_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}


def diagram_file(deck, name):
    """Full path of one picture, or None. Only plain names directly inside notes/diagrams/<deck>/."""
    if not deck or not name or any(x in (".", "..") or re.search(r"[\\/:]", x) for x in (deck, name)):
        return None
    if os.path.splitext(name)[1].lower() not in DIAG_TYPES:
        return None
    try:
        full = safe(f"{DIAG}/{deck}/{name}")
    except ValueError:
        return None
    return full if os.path.isfile(full) else None


def list_diagrams():
    root, out = os.path.join(ROOT, DIAG), []
    for deck in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        d = os.path.join(root, deck)
        if not os.path.isdir(d) or deck.startswith((".", "_")):
            continue
        items, topic, cur = [], "General", None
        for ln in read(f"{DIAG}/{deck}/index.md").splitlines():
            if ln.startswith("## "):
                topic, cur = ln[3:].strip(), None
            elif ln.startswith("### "):
                parts = [x.strip() for x in ln[4:].split("|")] + ["", ""]
                cur = {"topic": topic, "title": parts[0], "file": parts[1], "source": parts[2], "caption": ""}
                if diagram_file(deck, cur["file"]):
                    items.append(cur)
            elif cur and ln.strip():
                cur["caption"] = (cur["caption"] + " " + ln.strip()).strip()
        known = {i["file"] for i in items}
        for f in sorted(os.listdir(d)):  # dropped in by hand: still shown, just without a caption
            if f not in known and diagram_file(deck, f):
                items.append({"topic": "Not sorted yet", "title": os.path.splitext(f)[0], "file": f, "source": "", "caption": ""})
        if items:
            out.append({"deck": deck, "items": items})
    return out


# ---------------- auth ----------------
AUTH_REL = A("config/auth.json")
SESSIONS = {}
# 🫧 desktop bubble widget (tools/timer_widget.pyw): the browser pushes its timer state here every second,
# the widget reads it with a per-run token (config/widget.token) and can queue simple commands.
WIDGET = {"state": {}, "cmds": [], "token": secrets.token_urlsafe(24)}
WIDGET_CMDS = {"pause", "resume", "ext1", "ext2", "ext5", "ext10", "go", "start", "skip", "bubbleoff", "focuspage", "distract"}
FAILS = []
LOCK = threading.Lock()
FILE_LOCK = threading.RLock()
MUTATING = {"/api/settings", "/api/timer", "/api/sessions", "/api/save", "/api/card", "/api/quiz-result", "/api/log",
            "/api/inbox", "/api/focus", "/api/agenda/check", "/api/report", "/api/doubts", "/api/password", "/api/webauthn/register", "/api/webauthn/remove", "/api/webauthn/login"}


def auth_exists():
    return os.path.exists(safe(AUTH_REL))


def hash_pw(pw, salt, iters=PBKDF2_ITER):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iters).hex()


def set_auth(user, pw):
    salt = secrets.token_bytes(16)
    write(AUTH_REL, json.dumps({"user": user, "salt": salt.hex(), "hash": hash_pw(pw, salt), "iter": PBKDF2_ITER}, indent=1))


def check_auth(user, pw):
    try:
        a = json.loads(read(AUTH_REL))
        good_user = hmac.compare_digest(user.encode("utf-8"), a["user"].encode("utf-8"))
        good_pw = hmac.compare_digest(hash_pw(pw, bytes.fromhex(a["salt"]), a.get("iter", PBKDF2_ITER)), a["hash"])
        return good_user and good_pw
    except Exception:
        return False


def auth_user():
    try:
        return json.loads(read(AUTH_REL)).get("user", "")
    except Exception:
        return ""


def new_session(user):
    tok = secrets.token_urlsafe(32)
    with LOCK:
        SESSIONS[tok] = {"user": user, "exp": time.time() + SESSION_TTL}
    return tok


def locked_out():
    now = time.time()
    with LOCK:
        FAILS[:] = [t for t in FAILS if now - t < 300]
        return len(FAILS) >= 5 and now - FAILS[-1] < 60


# ---------------- fingerprint sign-in (Windows Hello via WebAuthn) ----------------
# Only the PUBLIC key of a Windows Hello credential is stored (config/webauthn.json, never in Git).
# The fingerprint itself never leaves Windows; the browser only returns a signature we check here.
import base64

WA_REL = A("config/webauthn.json")
WA_RP = "localhost"  # WebAuthn needs a host name, so the app must be opened at http://localhost:8788
WA_PENDING = {"reg": {}, "login": {}}


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def cbor(d, i=0):
    """Tiny CBOR reader — just enough for WebAuthn attestation objects and COSE keys."""
    ib = d[i]
    mt, ai = ib >> 5, ib & 31
    i += 1
    if ai < 24:
        val = ai
    elif ai in (24, 25, 26, 27):
        n = 1 << (ai - 24)
        val, i = int.from_bytes(d[i:i + n], "big"), i + n
    else:
        raise ValueError("cbor: unsupported length")
    if mt == 0:
        return val, i
    if mt == 1:
        return -1 - val, i
    if mt == 2:
        return d[i:i + val], i + val
    if mt == 3:
        return d[i:i + val].decode("utf-8"), i + val
    if mt == 4:
        out = []
        for _ in range(val):
            v, i = cbor(d, i)
            out.append(v)
        return out, i
    if mt == 5:
        out = {}
        for _ in range(val):
            k, i = cbor(d, i)
            v, i = cbor(d, i)
            out[k] = v
        return out, i
    if mt == 7:
        return {20: False, 21: True, 22: None}.get(ai), i
    raise ValueError("cbor: unsupported type")


# P-256 (secp256r1) for ES256 signatures
_P = 2**256 - 2**224 + 2**192 + 2**96 - 1
_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
_B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
_G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
      0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def _ec_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1 - 3) * pow(2 * y1, -1, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return x3, (lam * (x1 - x3) - y1) % _P


def _ec_mul(k, pt):
    r = None
    while k:
        if k & 1:
            r = _ec_add(r, pt)
        pt, k = _ec_add(pt, pt), k >> 1
    return r


def _der_sig(sig):
    if sig[0] != 0x30:
        raise ValueError("bad DER")
    i = 2
    vals = []
    for _ in range(2):
        if sig[i] != 0x02:
            raise ValueError("bad DER")
        n = sig[i + 1]
        vals.append(int.from_bytes(sig[i + 2:i + 2 + n], "big"))
        i += 2 + n
    return vals


def verify_sig(key, data, sig):
    h = hashlib.sha256(data).digest()
    if key["alg"] == -7:  # ES256
        x, y = int(key["x"], 16), int(key["y"], 16)
        if (y * y - (x ** 3 - 3 * x + _B)) % _P:
            return False
        r, s_ = _der_sig(sig)
        if not (0 < r < _N and 0 < s_ < _N):
            return False
        w = pow(s_, -1, _N)
        z = int.from_bytes(h, "big")
        pt = _ec_add(_ec_mul(z * w % _N, _G), _ec_mul(r * w % _N, (x, y)))
        return pt is not None and pt[0] % _N == r
    if key["alg"] == -257:  # RS256 (PKCS#1 v1.5)
        n, e = int(key["n"], 16), int(key["e"], 16)
        k = (n.bit_length() + 7) // 8
        em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
        t = bytes.fromhex("3031300d060960864801650304020105000420") + h
        return hmac.compare_digest(em, b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t)
    return False


def wa_load():
    try:
        return json.loads(read(WA_REL))
    except Exception:
        return {"creds": []}


def wa_save(d):
    write(WA_REL, json.dumps(d, indent=1))


def wa_challenge(kind):
    c = secrets.token_bytes(32)
    now = time.time()
    with LOCK:
        pend = WA_PENDING[kind]
        for k in [k for k, t in pend.items() if now - t > 120]:
            pend.pop(k, None)
        pend[b64u(c)] = now
    return b64u(c)


def wa_client_data(raw, kind):
    """Check clientDataJSON: right ceremony, a challenge we issued (single use), our own origin."""
    cd = json.loads(raw)
    if cd.get("type") != ("webauthn.create" if kind == "reg" else "webauthn.get"):
        raise ValueError("wrong ceremony")
    if cd.get("origin") != f"http://{WA_RP}:{PORT}":
        raise ValueError("wrong origin")
    with LOCK:
        t = WA_PENDING[kind].pop(cd.get("challenge", ""), None)
    if not t or time.time() - t > 120:
        raise ValueError("challenge expired, try again")


def wa_auth_data(ad):
    if ad[:32] != hashlib.sha256(WA_RP.encode()).digest():
        raise ValueError("wrong site")
    flags = ad[32]
    if not (flags & 1 and flags & 4):  # user present + user verified (fingerprint / PIN)
        raise ValueError("Windows Hello did not verify you")
    return flags, int.from_bytes(ad[33:37], "big")


def wa_register(user, b):
    wa_client_data(unb64u(b["clientDataJSON"]), "reg")
    att, _ = cbor(unb64u(b["attestationObject"]))
    ad = att["authData"]
    flags, count = wa_auth_data(ad)
    if not flags & 64:
        raise ValueError("no credential in the response")
    n = int.from_bytes(ad[53:55], "big")
    cid = ad[55:55 + n]
    cose, _ = cbor(ad, 55 + n)
    alg = cose.get(3)
    if alg == -7 and cose.get(1) == 2 and cose.get(-1) == 1:
        key = {"alg": -7, "x": cose[-2].hex(), "y": cose[-3].hex()}
    elif alg == -257 and cose.get(1) == 3:
        key = {"alg": -257, "n": cose[-1].hex(), "e": cose[-2].hex()}
    else:
        raise ValueError(f"unsupported key type {alg}")
    d = wa_load()
    d["creds"] = [c for c in d.get("creds", []) if c["id"] != b64u(cid)] + [{
        "id": b64u(cid), "user": user, "key": key, "count": count,
        "label": str(b.get("label") or "Windows Hello")[:40], "added": datetime.date.today().isoformat()}]
    wa_save(d)


def wa_login(b):
    d = wa_load()
    cred = next((c for c in d.get("creds", []) if c["id"] == str(b.get("id", ""))), None)
    if not cred:
        raise ValueError("this fingerprint is not set up here")
    raw = unb64u(b["clientDataJSON"])
    wa_client_data(raw, "login")
    ad = unb64u(b["authenticatorData"])
    _, count = wa_auth_data(ad)
    if not verify_sig(cred["key"], ad + hashlib.sha256(raw).digest(), unb64u(b["signature"])):
        raise ValueError("signature check failed")
    if count and count <= cred.get("count", 0):
        raise ValueError("credential counter went backwards")
    if cred["user"] != auth_user():
        raise ValueError("this fingerprint belongs to an old account")
    cred["count"] = count
    wa_save(d)
    return cred["user"]


# ---------------- settings ----------------
def load_settings():
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        cur = json.loads(read(A("config/settings.json"), "{}") or "{}")
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k in s:
                    s[k] = dict(s[k], **v) if isinstance(s[k], dict) and isinstance(v, dict) and k == "app" else v
    except Exception:
        pass
    return s


def clean_timer(t):
    t = t if isinstance(t, dict) else {}
    d = DEFAULT_SETTINGS["timer"]

    def rng(k, lo, hi):
        v = int(t.get(k, d[k]))
        if not lo <= v <= hi:
            raise ValueError(f"timer {k} must be {lo}–{hi}")
        return v
    labels = [str(x).strip()[:24] for x in t.get("labels", d["labels"]) if str(x).strip()][:12]
    return {"work": rng("work", 1, 180), "sessions": rng("sessions", 1, 12), "break": rng("break", 0, 60),
            "long_every": rng("long_every", 1, 12), "long_break": rng("long_break", 0, 90),
            "revision": rng("revision", 0, 30), "labels": labels or list(d["labels"]), "sound": bool(t.get("sound", True))}


def clean_settings(b):
    hexcol = re.compile(r"^#[0-9a-fA-F]{6}$")
    s = {}
    s["name"] = str(b.get("name", "Friend")).strip()[:40] or "Friend"
    s["theme"] = b.get("theme") if b.get("theme") in ("dark", "light", "system") else "dark"
    for k in ("accent", "accent2"):
        v = str(b.get(k, DEFAULT_SETTINGS[k]))
        if not hexcol.match(v):
            raise ValueError(f"{k} must be a colour like #7c9cff")
        s[k] = v
    r = int(b.get("refresh_seconds", 10))
    if not 5 <= r <= 300:
        raise ValueError("sync interval must be 5–300 seconds")
    s["refresh_seconds"] = r
    s["notifications"] = bool(b.get("notifications", True))
    t = b.get("targets", {})
    s["targets"] = {}
    for k in ("weekday", "sat", "sun"):
        v = float(t.get(k, DEFAULT_SETTINGS["targets"][k]))
        if not 0 <= v <= 12:
            raise ValueError("study targets must be 0–12 hours")
        s["targets"][k] = v
    s["timer"] = clean_timer(b.get("timer"))
    a, d = b.get("app") if isinstance(b.get("app"), dict) else {}, DEFAULT_SETTINGS["app"]
    marks = sorted({int(x) for x in a.get("alerts_focus", d["alerts_focus"]) if str(x).isdigit() and 1 <= int(x) <= 30}, reverse=True)[:5]
    s["app"] = {"start_with_windows": bool(a.get("start_with_windows", d["start_with_windows"])),
                "bubble_autostart": bool(a.get("bubble_autostart", d["bubble_autostart"])),
                "mini_timer": bool(a.get("mini_timer", d["mini_timer"])), "bot": bool(a.get("bot", d["bot"])),
                "bot_model": a.get("bot_model") if a.get("bot_model") in botmod.MODELS else "default", "alerts_focus": marks,
                "alert_break": bool(a.get("alert_break", d["alert_break"])), "alert_sound": bool(a.get("alert_sound", d["alert_sound"]))}
    s["milestones"] = []
    for m in b.get("milestones", [])[:12]:
        label, date = str(m.get("label", "")).strip()[:60], str(m.get("date", ""))
        if not label:
            continue
        datetime.date.fromisoformat(date)
        row, tm = {"label": label, "date": date}, str(m.get("time") or "").strip()
        if tm:
            if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", tm):
                raise ValueError(f"milestone time '{tm}' must be HH:MM")
            row["time"] = tm
        s["milestones"].append(row)
    s["reminders"] = []
    for m in b.get("reminders", [])[:20]:
        label, tm, days = str(m.get("label", "")).strip()[:60], str(m.get("time", "")), str(m.get("days", "daily")).lower()
        if not label:
            continue
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", tm):
            raise ValueError(f"reminder time '{tm}' must be HH:MM")
        if not all(x.strip() in DAY_SPECS for x in days.split(",")):
            raise ValueError(f"reminder days '{days}' not recognised")
        s["reminders"].append({"label": label, "time": tm, "days": days})
    return s


# ---------------- routine schedule (parsed from 03, weekday table) ----------------
def routine_blocks():
    blocks = []
    for ln in read("03-Daily-Routine.md").splitlines():
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        for i, c in enumerate(cells):
            m = re.match(r"^(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})$", c)
            if m:
                label = re.sub(r"\*\*|`", "", cells[i + 1] if i + 1 < len(cells) else "")
                blocks.append({"start": m.group(1).zfill(5), "end": m.group(2).zfill(5), "label": label,
                               "p": cells[0].replace("*", "") if i > 0 else ""})
                break
    return blocks


# ---------------- sync fingerprint ----------------
WATCH_FILES = ["06-Weekly-Log.md", "03-Daily-Routine.md", "04-90-Day-Plan.md", "05-Money-Plan.md", "07-Study-Protocol.md"]
WATCH_DIRS = ["notes", "labs", A("inbox"), A("flashcards"), A("quizzes"), A("config"), A("data")]


_FP = {"t": 0.0, "v": ""}


def fingerprint():
    now = time.time()
    if now - _FP["t"] < 0.5:
        return _FP["v"]
    _FP["v"], _FP["t"] = _fingerprint(), now
    return _FP["v"]


def _fingerprint():
    h = hashlib.md5()
    for rel in WATCH_FILES:
        try:
            st = os.stat(safe(rel))
            h.update(f"{rel}{st.st_mtime_ns}{st.st_size}".encode())
        except OSError:
            pass
    for d in WATCH_DIRS:
        for dp, dn, fn in os.walk(os.path.join(ROOT, d)):
            dn[:] = sorted(x for x in dn if not x.startswith((".", "__")))
            for f in sorted(fn):
                try:
                    st = os.stat(os.path.join(dp, f))
                    h.update(f"{dp}/{f}{st.st_mtime_ns}{st.st_size}".encode())
                except OSError:
                    pass
    return h.hexdigest()


# ---------------- dashboard / log / inbox ----------------
def week_log():
    t = read("06-Weekly-Log.md")
    m = re.search(r"^## (Week[^\n]*)", t, re.M)
    if not m:
        return "", []
    title, rest = m.group(1), t[m.start():]
    i = rest.find("**Daily log:**")
    lines = []
    if i >= 0:
        for ln in rest[i:].splitlines()[1:]:
            if ln.startswith("- "):
                lines.append(ln[2:])
            elif ln.strip() == "" and not lines:
                continue
            else:
                break
    return title, lines


def inbox_entries():
    return [l for l in read(A("inbox/log-inbox.md")).splitlines() if l.startswith("- ")]


def week_stats(lines):
    logged = [l for l in lines if "#1" in l]
    hours = 0.0
    for l in logged:
        m = re.search(r"study\s*~?([\d.]+)\s*/", l)
        if m:
            try:
                hours += float(m.group(1))
            except ValueError:
                pass
    return {"logged": len(logged), "hit": sum(1 for l in logged if re.search(r"#1\s*✓", l)), "hours": round(hours, 1)}


def focus_data():
    try:
        return json.loads(read(A("data/focus.json"), "{}") or "{}")
    except Exception:
        return {}


def dashboard():
    title, lines = week_log()
    inbox = [l[2:] for l in inbox_entries()]
    return {
        "week_title": title,
        "week_log": lines,
        "week_stats": week_stats(lines + inbox),
        "inbox": inbox,
        "cards_due": sum(1 for c in cards_with_progress() if c["due_now"]),
        "open_mistakes": len(re.findall(r"\|\s*Open\s*\|", read("labs/MISTAKES.md"))),
        "quiz_results": [l[2:] for l in read(A("quizzes/_results.md")).splitlines() if l.startswith("- ")][-5:],
        "focus_today": focus_data().get(datetime.date.today().isoformat(), 0)
        + sum(x["minutes"] for x in sessions_between(datetime.date.today().isoformat(), datetime.date.today().isoformat())),
    }


def add_log(line):
    d = datetime.date.today()
    if not read(A("inbox/log-inbox.md")):
        write(A("inbox/log-inbox.md"), INBOX_HEADER)
    append(A("inbox/log-inbox.md"), f"- {d.isoformat()} ({d.strftime('%a')}): {line.strip()[:600]}\n")


def inbox_op(b):
    ents = inbox_entries()
    i = int(b["index"])
    if not 0 <= i < len(ents):
        raise ValueError("that entry no longer exists — it may have just been filed by Claude")
    if b["action"] == "delete":
        ents.pop(i)
    elif b["action"] == "update":
        head, sep, _ = ents[i].partition("): ")
        ents[i] = f"{head}{sep}{b['line'].strip()[:600]}" if sep else "- " + b["line"].strip()[:600]
    else:
        raise ValueError("unknown action")
    write(A("inbox/log-inbox.md"), INBOX_HEADER + "".join(e + "\n" for e in ents))


def add_focus(minutes):
    minutes = int(minutes)
    if not 1 <= minutes <= 180:
        raise ValueError("minutes out of range")
    d = focus_data()
    k = datetime.date.today().isoformat()
    d[k] = d.get(k, 0) + minutes
    write(A("data/focus.json"), json.dumps(d, indent=1))


# ---------------- focus sessions (Engross-style log) ----------------
SESS_REL = A("data/sessions.json")


def load_sessions():
    try:
        v = json.loads(read(SESS_REL, "[]") or "[]")
        return v if isinstance(v, list) else []
    except Exception:
        return []


def sessions_between(f, t):
    return [x for x in load_sessions() if f <= x.get("date", "") <= t]


def sessions_op(b):
    ss = load_sessions()
    if b.get("action") == "delete":
        ss = [x for x in ss if x.get("id") != b.get("id")]
    elif b.get("action") == "add":
        date = str(b.get("date") or datetime.date.today().isoformat())
        datetime.date.fromisoformat(date)
        start = str(b.get("start", ""))
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", start):
            raise ValueError("start must be HH:MM")
        minutes, dist = int(b.get("minutes", 0)), int(b.get("distractions", 0))
        if not 1 <= minutes <= 600:
            raise ValueError("minutes must be 1–600")
        if not 0 <= dist <= 99:
            raise ValueError("distractions must be 0–99")
        mode = b.get("mode") if b.get("mode") in ("timer", "stopwatch", "manual") else "manual"
        ss.append({"id": secrets.token_hex(6), "date": date, "start": start, "minutes": minutes,
                   "label": str(b.get("label", "")).strip()[:24], "distractions": dist,
                   "note": str(b.get("note", "")).strip()[:200], "mode": mode})
    else:
        raise ValueError("unknown action")
    ss.sort(key=lambda x: (x.get("date", ""), x.get("start", "")))
    write(SESS_REL, json.dumps(ss, indent=1, ensure_ascii=False))


# ---------------- flashcards (Leitner) ----------------
def parse_cards():
    cards = []
    for rel in md_files(A("flashcards")):
        deck = os.path.basename(rel)[:-3]
        for block in re.split(r"^## Q:\s*", read(rel), flags=re.M)[1:]:
            parts = re.split(r"^A:\s*", block, maxsplit=1, flags=re.M)
            if len(parts) < 2:
                continue
            q, a = parts[0].strip(), parts[1].strip()
            cards.append({"id": hashlib.md5((deck + "|" + q).encode("utf-8")).hexdigest()[:10], "deck": deck, "q": q, "a": a})
    return cards


def load_progress():
    try:
        return json.loads(read(A("flashcards/_progress.json"), "{}") or "{}")
    except Exception:
        return {}


def cards_with_progress():
    prog, today = load_progress(), datetime.date.today().isoformat()
    out = []
    for c in parse_cards():
        p = prog.get(c["id"], {})
        c["box"] = p.get("box", 1)
        c["due_now"] = p.get("due", "0000-00-00") <= today
        c["last"] = p.get("last", "")
        out.append(c)
    return out


def grade_card(cid, result):
    prog = load_progress()
    p = prog.get(cid, {"box": 1, "seen": 0, "miss": 0})
    if result == "knew":
        p["box"] = min(5, p.get("box", 1) + 1)
        days = max(1, INTERVAL[p["box"]])
    elif result == "partial":  # 🟡 partly knew (Dec 1, his ask): same box, back tomorrow
        p["box"], p["partial"], days = p.get("box", 1), p.get("partial", 0) + 1, 1
    else:
        p["box"], p["miss"], days = 1, p.get("miss", 0) + 1, 1
    p["seen"] = p.get("seen", 0) + 1
    p["last"] = result if result in ("knew", "partial") else "miss"
    p["due"] = (datetime.date.today() + datetime.timedelta(days=days)).isoformat()
    prog[cid] = p
    write(A("flashcards/_progress.json"), json.dumps(prog, indent=1))


# ---------------- quizzes ----------------
def parse_quiz(rel):
    text = read(rel)
    tm = re.search(r"^# (.+)$", text, re.M)
    questions = []
    for block in re.split(r"^## ", text, flags=re.M)[1:]:
        q_lines, opts, exp = [], [], []
        for ln in block.strip().splitlines():
            m = re.match(r"^- \[( |x|X)\]\s*(.*)", ln)
            if m:
                opts.append({"t": m.group(2), "ok": m.group(1).lower() == "x"})
            elif ln.startswith(">"):
                exp.append(ln[1:].strip())
            elif not opts:
                q_lines.append(ln)
        if opts:
            questions.append({"q": "\n".join(q_lines).strip(), "opts": opts, "exp": " ".join(exp)})
    return {"title": tm.group(1).strip() if tm else os.path.basename(rel), "questions": questions}


def quiz_result(b):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    missed = b.get("missed", [])
    if not read(A("quizzes/_results.md")):
        write(A("quizzes/_results.md"), "# Quiz results — app-written; Claude reads these at the Sunday review\n\n")
    names = "; ".join(m["q"].splitlines()[0][:80] for m in missed) or "none"
    timing = ""
    if b.get("timed"):
        used, limit = int(b.get("used", 0)), int(b.get("limit", 0))
        timing = f" | ⏱ timed {used // 60}:{used % 60:02d} of {limit // 60}:{limit % 60:02d}" + (" (time ran out)" if b.get("timeout") else "")
    append(A("quizzes/_results.md"), f"- {now} | {b.get('quiz')} | {b.get('score')}/{b.get('total')} | missed: {names}{timing}\n")
    if missed:
        rel = A("flashcards/quiz-misses.md")
        cur = read(rel)
        if not cur:
            cur = "# Quiz misses — auto-added by the app\n\n"
            write(rel, cur)
        for m in missed:
            q = re.sub(r"^\(missed \d+×\)\s*", "", re.sub(r"^Q\d+\.\s*", "", m["q"].strip()))
            if "## Q: " + q in cur:
                continue
            block = f"## Q: {q}\nA: {m['a'].strip()}\n\n"
            append(rel, block)
            cur += block
        track_wrong(b.get("quiz", ""), missed)


def quiz_cert(rel):
    base = os.path.basename(str(rel))[:-3] if str(rel).endswith(".md") else os.path.basename(str(rel))
    base = re.sub(r"^wrong-", "", base)
    base = re.sub(r"-set\d+$", "", base)
    return base or "general"


def track_wrong(rel, missed):
    """Per-course wrong-answer bank: every question ever missed stays here as a replayable MCQ,
    with a running miss count. Answering it right later does NOT remove it (his rule)."""
    cert = quiz_cert(rel)
    wrel = A(f"quizzes/wrong-{cert}.md")
    cur = read(wrel) or f"# Wrong answers — {cert.upper()} (every question you've ever missed; practise until it's boring)\n\n"
    for m in missed:
        opts = m.get("opts") or []
        if not opts:
            continue
        q = re.sub(r"^\(missed \d+×\)\s*", "", re.sub(r"^Q\d+\.\s*", "", m["q"].strip()))
        lines = q.splitlines()
        first, rest = lines[0].strip(), "\n".join(lines[1:]).strip()
        hit = re.search(r"^## \(missed (\d+)×\) " + re.escape(first) + r"$", cur, re.M)
        if hit:
            cur = cur[:hit.start()] + f"## (missed {int(hit.group(1)) + 1}×) {first}" + cur[hit.end():]
            continue
        block = f"## (missed 1×) {first}\n" + (rest + "\n" if rest else "")
        for o in opts:
            block += f"- [{'x' if o.get('ok') else ' '}] {str(o.get('t', '')).strip()}\n"
        if m.get("exp"):
            block += f"> {str(m['exp']).strip()}\n"
        cur += block + "\n"
    write(wrel, cur)


# ---------------- labs ----------------
def scan_labs():
    base = os.path.join(ROOT, "labs")
    tracks = []
    if not os.path.isdir(base):
        return {"tracks": tracks}
    for entry in sorted(os.listdir(base)):
        tdir = os.path.join(base, entry)
        if not os.path.isdir(tdir) or entry.startswith((".", "_")) or entry == "solutions":
            continue
        labs = []
        for item in sorted(os.listdir(tdir)):
            idir, rel = os.path.join(tdir, item), f"labs/{entry}/{item}"
            if os.path.isdir(idir) and item != "solutions" and os.path.exists(os.path.join(idir, "README.md")):
                labs.append({
                    "name": item, "readme": f"{rel}/README.md",
                    "findings": f"{rel}/FINDINGS.md" if os.path.exists(os.path.join(idir, "FINDINGS.md")) else None,
                    "files": [f"{rel}/{x}" for x in sorted(os.listdir(idir))
                              if x not in ("README.md", "FINDINGS.md") and os.path.isfile(os.path.join(idir, x))],
                })
            elif item.endswith(".md") and item.startswith("lab-"):
                labs.append({"name": item[:-3], "readme": rel, "findings": None, "files": []})
        if labs:
            tracks.append({"track": entry, "labs": labs})
    return {"tracks": tracks}


# ---------------- 🤖 in-app assistant (bot.py → Claude Code CLI) ----------------
import sys as _sys
if APP_DIR not in _sys.path:
    _sys.path.insert(0, APP_DIR)
import bot as botmod

BOT = botmod.Bot(ROOT, APP_DIR)


# ---------------- HTTP ----------------
class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/plain; charset=utf-8", cookie=None, csp=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, cookie=None):
        return self._send(200, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", cookie)

    def _token(self):
        # Manual parse: browsers send ALL localhost cookies (from any port/project); one odd cookie
        # must never break ours, so no strict SimpleCookie here.
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "dr_session" and v.strip():
                return v.strip().strip('"')
        return None

    def _user(self):
        tok = self._token()
        if not tok:
            return None
        with LOCK:
            s = SESSIONS.get(tok)
            if not s or s["exp"] < time.time():
                SESSIONS.pop(tok, None)
                return None
            s["exp"] = time.time() + SESSION_TTL
            return s["user"]

    @staticmethod
    def _cookie(tok, max_age=SESSION_TTL):
        return f"dr_session={tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}"

    def _host_ok(self):
        """DNS-rebinding guard: only answer requests addressed to this PC's own app."""
        return self.headers.get("Host", "") in ALLOWED_HOSTS

    def _seen(self):
        if not self.path.startswith(("/api/widget/", "/api/version", "/api/bye")):
            ACTIVITY["t"] = time.time()

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "bad host")
        self._seen()
        try:
            url = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(url.query)
            p = url.path
            if p == "/":
                return self._send(200, PAGE, "text/html; charset=utf-8")
            if p.startswith("/sounds/"):  # 🎧 audio files he put in Dream App/sounds
                if not self._user():
                    return self._send(401, "sign in required")
                name = urllib.parse.unquote(p[len("/sounds/"):])
                full = os.path.join(APP_DIR, "sounds", os.path.basename(name))
                ext = os.path.splitext(full)[1].lower()
                types = {".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".webm": "audio/webm", ".flac": "audio/flac"}
                if ext not in types or not os.path.isfile(full):
                    return self._send(404, "no such sound")
                with open(full, "rb") as f:
                    return self._send(200, f.read(), types[ext])
            if p.startswith("/diagram/"):  # 🖼️ pictures in notes/diagrams/<deck>/
                if not self._user():
                    return self._send(401, "sign in required")
                parts = [urllib.parse.unquote(x) for x in p[len("/diagram/"):].split("/")]
                full = diagram_file(*parts) if len(parts) == 2 else None
                if not full:
                    return self._send(404, "no such diagram")
                with open(full, "rb") as f:  # sandbox: an SVG opened on its own can never run a script
                    return self._send(200, f.read(), DIAG_TYPES[os.path.splitext(full)[1].lower()],
                                      csp="default-src 'none'; style-src 'unsafe-inline'; sandbox")
            m_ic = re.match(r"^/icon(?:-(\d+))?\.png$", p)
            if m_ic or p == "/favicon.ico":
                size = m_ic.group(1) if m_ic and m_ic.group(1) else "256"
                if size not in ("16", "24", "32", "48", "64", "96", "128", "192", "256", "512"):
                    return self._send(404, "no such size")
                try:
                    with open(os.path.join(APP_DIR, "assets", f"icon-{size}.png"), "rb") as f:
                        return self._send(200, f.read(), "image/png")
                except OSError:
                    return self._send(404, "no icon")
            if p == "/manifest.webmanifest":
                return self._send(200, json.dumps({"name": "Dream Routine", "short_name": "Dream Routine", "start_url": "/",
                                                   "display": "standalone", "background_color": "#1e1e1e", "theme_color": "#5e5ce6",
                                                   "icons": [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any"}
                                                             for n in (16, 24, 32, 48, 64, 96, 128, 192, 256, 512)]}),
                                  "application/manifest+json")
            if p == "/api/version":  # the launcher asks this before opening the window
                return self._json({"version": APP_VERSION, "update": code_changed(),
                                   "window": time.time() - ACTIVITY["t"] < 20})
            if p == "/api/ping":
                return self._json({"ok": True})

            if p == "/api/session":
                u = self._user()
                st = load_settings()
                return self._json({"authed": bool(u), "user": u or "", "setup_needed": not auth_exists(), "native_toasts": TOAST["ok"],
                                   "fingerprint": bool(wa_load().get("creds")),
                                   "look": {"theme": st["theme"], "accent": st["accent"], "accent2": st["accent2"]}})
            if p == "/api/widget/state":
                if not hmac.compare_digest(self.headers.get("X-Widget-Token", ""), WIDGET["token"]):
                    return self._send(403, "bad widget token")
                if time.time() - WIDGET.get("off", 0) > 3:
                    WIDGET["seen"] = time.time()
                with LOCK:
                    show, WIDGET["show"] = WIDGET.get("show", False), False
                bye = ACTIVITY.get("bye", 0)
                return self._json({"state": WIDGET["state"], "now": time.time() * 1000, "show": show,
                                   "browser_age": round(time.time() - ACTIVITY["t"], 1),
                                   "app_closed": bool(bye and bye > ACTIVITY["t"] and time.time() - bye > 4)})
            if not self._user():
                return self._send(401, "sign in required")
            if p == "/api/settings":
                return self._json(load_settings())
            if p == "/api/sync":
                return self._json({"fp": fingerprint(), "server_time": datetime.datetime.now().isoformat(timespec="seconds"),
                                   "update": code_changed(), "version": APP_VERSION})
            if p == "/api/schedule":
                return self._json({"blocks": routine_blocks()})
            if p == "/api/sessions":
                f, t = q.get("from", ["0000-01-01"])[0], q.get("to", ["9999-12-31"])[0]
                if not (re.match(r"^\d{4}-\d{2}-\d{2}$", f) and re.match(r"^\d{4}-\d{2}-\d{2}$", t)):
                    return self._send(400, "dates must be YYYY-MM-DD")
                return self._json(sessions_between(f, t))
            if p == "/api/dashboard":
                return self._json(dashboard())
            if p == "/api/cards":
                return self._json({"cards": cards_with_progress()})
            if p == "/api/quizzes":
                out = []
                hist = {}  # basename -> list of (when, score, total) from _results.md
                for ln in read(A("quizzes/_results.md")).splitlines():
                    mres = re.match(r"^- (\S+ \S+) \| (.+?) \| (\d+)/(\d+)", ln)
                    if mres:
                        hist.setdefault(os.path.basename(mres.group(2).strip()), []).append(
                            (mres.group(1), int(mres.group(3)), int(mres.group(4))))
                for r in sorted(md_files(A("quizzes")), key=lambda r: (not os.path.basename(r).startswith("wrong-"), r)):
                    z = parse_quiz(r)
                    h = hist.get(os.path.basename(r), [])
                    pct = lambda t: round(100 * t[1] / t[2]) if t[2] else 0
                    out.append({"rel": r, "title": z["title"], "count": len(z["questions"]),
                                "attempts": len(h), "last": pct(h[-1]) if h else None,
                                "last_when": h[-1][0] if h else "", "best": max(map(pct, h)) if h else None})
                return self._json(out)
            if p == "/api/quiz":
                return self._json(parse_quiz(q.get("path", [""])[0]))
            if p == "/api/labs":
                return self._json(scan_labs())
            if p == "/api/doubts":
                return self._json(list_doubts())
            if p == "/api/diagrams":
                return self._json(list_diagrams())
            if p == "/api/sounds":
                d = os.path.join(APP_DIR, "sounds")
                os.makedirs(d, exist_ok=True)
                return self._json(sorted(f for f in os.listdir(d) if os.path.splitext(f)[1].lower() in (".mp3", ".ogg", ".wav", ".m4a", ".webm", ".flac")))
            if p == "/api/reports":
                return self._json(list_reports())
            if p == "/api/agenda":
                return self._json(today_agenda(q.get("date", [None])[0]))
            if p == "/api/widget/status":
                alive = time.time() - WIDGET.get("seen", 0) < 6
                return self._json({"alive": alive, "error": "" if alive else widget_error()})
            if p == "/api/tips":
                return self._json(parse_tips())
            if p == "/api/notes":
                os.makedirs(os.path.join(ROOT, "notes"), exist_ok=True)
                return self._json(md_files("notes"))
            if p == "/api/file":
                rel = q.get("path", [""])[0].replace("\\", "/")
                if locked_path(rel):
                    return self._send(403, "locked in the app")
                fp = safe(rel)
                if not os.path.exists(fp):  # fresh install: friendly placeholder instead of an error
                    return self._send(200, f"# 📄 {os.path.basename(rel)}\n\nThis file doesn't exist yet.\n\n"
                                           f"Create `{rel}` next to the app folder (copy it from `starter/` in the repo) "
                                           "and this page fills in automatically.\n")
                with open(fp, encoding="utf-8", errors="replace") as f:
                    return self._send(200, f.read())
            return self._send(404, "not found")
        except Exception as e:
            return self._send(500, f"error: {e}")

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, "bad host")
        self._seen()
        if self.path in MUTATING:  # read-modify-write on files: one at a time, so parallel requests never lose data
            with FILE_LOCK:
                return self._do_post()
        return self._do_post()

    def _do_post(self):
        try:
            origin = self.headers.get("Origin")
            if origin and origin not in ALLOWED_ORIGINS:
                return self._send(403, "bad origin")
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._send(415, "json only")
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            p = self.path

            if p == "/api/setup":
                if auth_exists():
                    return self._send(403, "account already exists")
                user, pw = str(b.get("user", "")).strip(), str(b.get("password", ""))
                if not re.match(r"^[A-Za-z0-9_.-]{3,32}$", user):
                    return self._send(400, "Username: 3–32 letters, numbers, _ . -")
                if len(pw) < 8:
                    return self._send(400, "Password: at least 8 characters")
                set_auth(user, pw)
                return self._send(200, "ok", cookie=self._cookie(new_session(user)))
            if p == "/api/login":
                if locked_out():
                    return self._send(429, "Too many attempts — wait a minute and try again")
                user, pw = str(b.get("user", ""))[:40], str(b.get("password", ""))[:200]
                if check_auth(user, pw):
                    return self._send(200, "ok", cookie=self._cookie(new_session(user)))
                with LOCK:
                    FAILS.append(time.time())
                time.sleep(0.8)
                return self._send(401, "Wrong username or password")

            if p == "/api/bye":  # an app window is closing (or reloading — it pings again within a second if so)
                ACTIVITY["bye"] = time.time()
                return self._json({"ok": True})
            if p == "/api/webauthn/login/options":
                creds = wa_load().get("creds", [])
                if not creds:
                    return self._send(404, "No fingerprint set up yet — sign in with your password, then Settings → Fingerprint")
                return self._json({"challenge": wa_challenge("login"), "rpId": WA_RP, "timeout": 60000, "userVerification": "required",
                                   "allowCredentials": [{"type": "public-key", "id": c["id"], "transports": ["internal"]} for c in creds]})
            if p == "/api/webauthn/login":
                if locked_out():
                    return self._send(429, "Too many attempts — wait a minute and try again")
                try:
                    who = wa_login(b)
                except Exception as e:
                    with LOCK:
                        FAILS.append(time.time())
                    return self._send(401, f"Fingerprint sign-in failed: {e}")
                return self._send(200, "ok", cookie=self._cookie(new_session(who)))

            if p == "/api/widget/cmd":
                if not hmac.compare_digest(self.headers.get("X-Widget-Token", ""), WIDGET["token"]):
                    return self._send(403, "bad widget token")
                cmd = str(b.get("cmd", ""))
                if cmd in WIDGET_CMDS:
                    with LOCK:
                        WIDGET["cmds"] = (WIDGET["cmds"] + [cmd])[-5:]
                        if cmd == "bubbleoff":  # the clock is closing itself: report it off right away
                            WIDGET["seen"], WIDGET["off"] = 0, time.time()
                return self._json({"ok": True})

            user = self._user()
            if not user:
                return self._send(401, "sign in required")
            if p == "/api/timerstate":
                with LOCK:
                    WIDGET["state"] = b.get("state", {}) if isinstance(b.get("state"), dict) else {}
                    cmds, WIDGET["cmds"] = WIDGET["cmds"], []
                return self._json({"cmds": cmds})
            if p.startswith("/api/bot/"):
                if not load_settings()["app"].get("bot", True):
                    return self._send(403, "The assistant is switched off in Settings")
                try:
                    if p == "/api/bot/send":
                        return self._json({"id": BOT.start(b.get("message"), str(b.get("mode", "ask")), str(b.get("context") or ""),
                                                           str(b.get("session") or ""), load_settings()["app"].get("bot_model", "default"))})
                    if p == "/api/bot/poll":
                        return self._json(BOT.poll(str(b.get("id", ""))))
                    if p == "/api/bot/stop":
                        return self._json(BOT.stop())
                    if p == "/api/bot/undo":
                        return self._json(BOT.undo())
                    if p == "/api/bot/status":
                        return self._json(BOT.status())
                except botmod.BotError as e:
                    return self._send(400, str(e))
            if p == "/api/restart":
                threading.Thread(target=restart_server, daemon=True).start()
                return self._json({"ok": True})
            if p == "/api/notify":
                if b.get("clear"):
                    return self._json({"ok": clear_toasts(str(b.get("clear")))})
                ok = show_toast(str(b.get("title", "Dream Routine")), str(b.get("body", "")), bool(b.get("sticky")),
                                str(b.get("tag", "")), str(b.get("group", "dr")), str(b.get("page", "today")))
                return self._json({"ok": ok})
            if p == "/api/widget/launch":
                return self._json(request_widget_launch())
            if p == "/api/widget/stop":
                stop_widget()
                WIDGET["seen"] = 0
                return self._json({"ok": True})
            if p == "/api/logout":
                tok = self._token()
                if tok:
                    with LOCK:
                        SESSIONS.pop(tok, None)
                return self._send(200, "ok", cookie=self._cookie("", 0))
            if p == "/api/webauthn/register/options":
                if not check_auth(user, str(b.get("password", ""))):
                    time.sleep(0.8)
                    return self._send(401, "Password is wrong")
                creds = wa_load().get("creds", [])
                return self._json({"challenge": wa_challenge("reg"), "rp": {"name": "Dream Routine", "id": WA_RP},
                                   "user": {"id": b64u(hashlib.sha256(user.encode()).digest()[:16]), "name": user, "displayName": user},
                                   "pubKeyCredParams": [{"type": "public-key", "alg": -7}, {"type": "public-key", "alg": -257}],
                                   "authenticatorSelection": {"authenticatorAttachment": "platform", "userVerification": "required",
                                                              "residentKey": "discouraged"},
                                   "excludeCredentials": [{"type": "public-key", "id": c["id"]} for c in creds],
                                   "timeout": 60000, "attestation": "none"})
            if p == "/api/webauthn/register":
                try:
                    wa_register(user, b)
                except Exception as e:
                    return self._send(400, f"Could not save the fingerprint: {e}")
                return self._json({"ok": True})
            if p == "/api/webauthn/list":
                return self._json({"creds": [{"id": c["id"], "label": c.get("label", ""), "added": c.get("added", "")}
                                             for c in wa_load().get("creds", [])]})
            if p == "/api/webauthn/remove":
                d = wa_load()
                d["creds"] = [c for c in d.get("creds", []) if c["id"] != str(b.get("id", ""))] if b.get("id") else []
                wa_save(d)
                return self._json({"ok": True})
            if p == "/api/password":
                if not check_auth(user, str(b.get("old", ""))):
                    time.sleep(0.8)
                    return self._send(401, "Current password is wrong")
                if len(str(b.get("new", ""))) < 8:
                    return self._send(400, "New password: at least 8 characters")
                set_auth(user, str(b["new"]))
                return self._send(200, "ok")
            if p == "/api/settings":
                try:
                    s = clean_settings(b)
                except (ValueError, TypeError) as e:
                    return self._send(400, str(e))
                write(A("config/settings.json"), json.dumps(s, indent=2, ensure_ascii=False))
                threading.Thread(target=set_startup, args=(s["app"]["start_with_windows"],), daemon=True).start()
                return self._json(s)
            if p == "/api/timer":
                try:
                    st = load_settings()
                    st["timer"] = clean_timer(b)
                except (ValueError, TypeError) as e:
                    return self._send(400, str(e))
                write(A("config/settings.json"), json.dumps(st, indent=2, ensure_ascii=False))
                return self._json(st["timer"])
            if p == "/api/doubts":
                try:
                    return self._json(doubt_add(b) if b.get("q") else doubt_set(b))
                except (ValueError, TypeError) as e:
                    return self._send(400, str(e))
            if p == "/api/report":
                try:
                    return self._json({"ok": True, "line": add_report(b)})
                except (ValueError, TypeError) as e:
                    return self._send(400, str(e))
            if p == "/api/agenda/check":
                try:
                    return self._json(ag_update(b))
                except (ValueError, TypeError) as e:
                    return self._send(400, str(e))
            if p == "/api/sessions":
                try:
                    sessions_op(b)
                except (ValueError, TypeError) as e:
                    return self._send(400, str(e))
                return self._send(200, "ok")
            if p == "/api/save":
                if not writable(b["path"]):
                    return self._send(403, "only FINDINGS.md and notes/*.md are editable")
                write(norm_rel(b["path"]), b["content"])
            elif p == "/api/card":
                grade_card(b["id"], b["result"])
            elif p == "/api/quiz-result":
                quiz_result(b)
            elif p == "/api/log":
                add_log(b["line"])
            elif p == "/api/inbox":
                inbox_op(b)
            elif p == "/api/focus":
                add_focus(b["minutes"])
            else:
                return self._send(404, "not found")
            return self._send(200, "ok")
        except Exception as e:
            return self._send(500, f"error: {e}")

    def log_message(self, *a):
        pass


PAGE = r"""<!DOCTYPE html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Dream Routine</title>
<link rel="icon" type="image/png" sizes="16x16" href="/icon-16.png"><link rel="icon" type="image/png" sizes="32x32" href="/icon-32.png"><link rel="icon" type="image/png" sizes="48x48" href="/icon-48.png"><link rel="icon" type="image/png" sizes="96x96" href="/icon-96.png"><link rel="icon" type="image/png" sizes="192x192" href="/icon-192.png"><link rel="apple-touch-icon" href="/icon.png"><link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#5e5ce6"><text y='.9em' font-size='90'>🌙</text></svg>">
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<style>
:root{--acc:#0a84ff;--acc2:#5e5ce6;--ok:#30d158;--bad:#ff453a;--warn:#ff9f0a;--r:12px}
[data-theme=light]{--bg:#f5f5f7;--side:#ebebef;--card:#ffffff;--card2:#f0f0f3;--field:#ffffff;--segon:#ffffff;--line:rgba(0,0,0,.09);--line2:rgba(0,0,0,.17);--text:#1d1d1f;--mut:#6e6e73;--hover:rgba(0,0,0,.05);--shadow:0 1px 3px rgba(0,0,0,.06)}
[data-theme=dark]{--bg:#1e1e1e;--side:#252527;--card:#2c2c2e;--card2:#3a3a3c;--field:#1c1c1e;--segon:#636366;--line:rgba(255,255,255,.09);--line2:rgba(255,255,255,.18);--text:#f5f5f7;--mut:#98989d;--hover:rgba(255,255,255,.06);--shadow:0 1px 3px rgba(0,0,0,.35)}
*{box-sizing:border-box}html,body{height:100%}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Inter","Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;font-feature-settings:"cv11","ss01";letter-spacing:-.006em;font-size:14px;line-height:1.45;overflow:hidden;-webkit-font-smoothing:antialiased;transition:background .25s,color .25s}
.aurora{display:none}
.glass{background:var(--card);border:1px solid var(--line);box-shadow:var(--shadow)}
#app{display:flex;height:100vh}
#side{width:220px;min-width:220px;margin:0;border-radius:0;border:0;border-right:1px solid var(--line);box-shadow:none;background:var(--side);padding:14px 10px;display:flex;flex-direction:column;overflow-y:auto}
.brand{font-weight:700;font-size:15px;padding:6px 10px 14px;color:var(--text);letter-spacing:-.1px}
.nav{display:flex;align-items:center;gap:10px;padding:6px 10px;margin:1px 0;border-radius:7px;cursor:default;color:var(--text);font-size:13.5px;user-select:none}
.nav:hover{background:var(--hover)}
.nav.on{background:var(--acc);color:#fff}
.nav .k{margin-left:auto;font-size:10.5px;opacity:.45}.nav.on .k{opacity:.8}
.sidefoot{margin-top:auto;padding-top:12px;border-top:1px solid var(--line);display:flex;flex-direction:column;gap:8px;font-size:12px;color:var(--mut)}
.seg{display:flex;background:var(--card2);border-radius:8px;padding:2px;gap:2px}
.seg button{flex:1;background:transparent;color:var(--text);padding:4px 6px;font-size:12px;font-weight:500;border-radius:6px;border:0}
.seg button.on{background:var(--segon);box-shadow:0 1px 2px rgba(0,0,0,.2)}
.seg button:hover{filter:none}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:6px;vertical-align:middle}.dot.ok{background:var(--ok)}.dot.bad{background:var(--bad)}
#mainwrap{flex:1;display:flex;flex-direction:column;min-width:0;background:var(--bg)}
#top{display:flex;align-items:center;gap:16px;margin:0;border-radius:0;border:0;border-bottom:1px solid var(--line);box-shadow:none;background:var(--bg);padding:10px 28px;min-height:52px}
#clock{font-size:17px;font-weight:600;font-variant-numeric:tabular-nums}
#nowpill{font-size:13px;color:var(--mut);flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#nowpill b{color:var(--text);font-weight:600}.sep{opacity:.4;margin:0 6px}
#main{flex:1;overflow-y:auto;padding:24px 32px 48px}
.view{animation:rise .2s ease-out}@keyframes rise{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.skeleton{height:140px;border-radius:var(--r);background:var(--card);opacity:.6}
h1.page{font-size:24px;margin:0 0 4px;font-weight:700;letter-spacing:-.3px}.sub{color:var(--mut);margin-bottom:18px}
h3{margin:0 0 10px;font-size:14.5px;font-weight:600}h4{margin:16px 0 6px;color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.06em;font-weight:600}
.card{border-radius:var(--r);padding:16px 18px;margin-bottom:14px}
.hero{border-radius:var(--r);padding:20px 24px;margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;gap:20px}
.hero h1{margin:4px 0 6px;font-size:26px;font-weight:700;letter-spacing:-.4px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px;margin-bottom:16px}.grid .card{margin-bottom:0}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px}@media(max-width:1150px){.two{grid-template-columns:1fr}}
.stat{display:flex;align-items:center;gap:12px}.emoji{font-size:21px;width:40px;height:40px;display:grid;place-items:center;border-radius:10px;background:var(--card2)}
.strong{font-weight:600}.xl{font-size:22px;line-height:1.15;font-weight:700}
.clickable{cursor:pointer;transition:background .15s,border-color .15s}.clickable:hover{border-color:var(--line2);background:var(--card2)}
.ringwrap{position:relative;display:grid;place-items:center}.ringval{position:absolute;font-weight:700;font-size:15px}.ringval small{font-size:10px;opacity:.6;margin-left:1px}.ringval.big{font-size:22px}
.ringbg{fill:none;stroke:var(--card2);stroke-width:6}.ringfg{transition:stroke-dashoffset .8s ease}
.lbl{color:var(--mut);font-size:12.5px}.small{font-size:11.5px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0}.between{justify-content:space-between}.center{justify-content:center;text-align:center}
button{background:var(--acc);color:#fff;border:0;border-radius:7px;padding:7px 14px;cursor:pointer;font-weight:500;font-size:13.5px;font-family:inherit;transition:filter .12s}
button:hover{filter:brightness(1.08)}button:active{filter:brightness(.9)}
button.ghost{background:var(--card2);color:var(--text);border:1px solid var(--line)}
button.ok{background:var(--ok);color:#fff}button.bad{background:var(--bad);color:#fff}
button.icon{background:transparent;padding:3px 6px;font-size:13px;border:0}
button.chip{background:var(--card2);color:var(--text);border:1px solid var(--line);padding:4px 12px;font-size:12.5px;border-radius:20px}button.chip.on{background:var(--acc);color:#fff;border-color:transparent}
button:disabled{cursor:default;opacity:.5;filter:none}
input,select,textarea{background:var(--field);color:var(--text);border:1px solid var(--line2);border-radius:6px;padding:6px 9px;font:inherit;font-size:13.5px}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--acc);box-shadow:0 0 0 3px color-mix(in srgb,var(--acc) 30%,transparent)}
input[type=color]{padding:1px;width:40px;height:30px;cursor:pointer}
.form{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.form label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--mut)}.form .wide{grid-column:span 2}.form .full{grid-column:1/-1}
.tpl{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:12px;background:var(--card2);border:1px solid var(--line);border-radius:7px;padding:9px;margin:12px 0;color:var(--text)}
.logline{display:flex;gap:8px;align-items:flex-start;padding:8px 0;border-bottom:1px solid var(--line);font-size:13px;line-height:1.5}.logline:last-child{border:0}.logline .ltxt{flex:1}.pend{color:var(--warn)}.acts{white-space:nowrap}
textarea{width:100%;min-height:340px;font-family:"SF Mono",Menlo,Consolas,monospace;font-size:12.5px;line-height:1.55}textarea.tall{min-height:62vh}
.doc{line-height:1.6}.doc pre,pre.code{background:var(--card2);padding:12px 14px;border-radius:8px;overflow-x:auto;font-size:12.5px;font-family:"SF Mono",Menlo,Consolas,monospace}
.doc code{background:var(--card2);padding:1px 5px;border-radius:5px;font-family:"SF Mono",Menlo,Consolas,monospace;font-size:.92em}
.doc table{border-collapse:collapse;margin:10px 0;display:block;overflow-x:auto}.doc td,.doc th{border:1px solid var(--line);padding:6px 10px;vertical-align:top}.doc th{background:var(--card2)}.doc a{color:var(--acc)}
.timer{font-size:52px;font-weight:300;text-align:center;font-variant-numeric:tabular-nums;letter-spacing:1px;margin:4px 0;color:var(--text)}.timer.running{color:var(--acc)}
.bar{height:5px;border-radius:5px;background:var(--card2);overflow:hidden;margin:6px 0 14px}.bar i{display:block;height:100%;background:var(--acc);transition:width .4s}
.flip{perspective:1400px;max-width:740px;margin:16px auto;cursor:pointer}
.flipin{position:relative;height:320px;transition:transform .6s cubic-bezier(.2,.8,.2,1);transform-style:preserve-3d}
.flip.on .flipin{transform:rotateY(180deg)}
.face{position:absolute;inset:0;backface-visibility:hidden;-webkit-backface-visibility:hidden;border-radius:14px;padding:28px 34px;display:flex;flex-direction:column;justify-content:center;overflow:auto;font-size:16px;line-height:1.6}
.face .tag{position:absolute;top:14px;left:20px;font-size:10.5px;text-transform:uppercase;letter-spacing:.08em;color:var(--mut)}
.back{transform:rotateY(180deg);border-color:var(--acc)}
.opts{display:flex;flex-direction:column;gap:8px;margin-top:14px}
.opt{text-align:left;background:var(--card);color:var(--text);border:1px solid var(--line2);font-weight:400;padding:11px 14px;border-radius:9px}
.opt:hover:not(:disabled){border-color:var(--acc);filter:none}.opt.right{border-color:var(--ok);background:color-mix(in srgb,var(--ok) 14%,var(--card))}.opt.wrong{border-color:var(--bad);background:color-mix(in srgb,var(--bad) 14%,var(--card));animation:shake .3s}
@keyframes shake{25%{transform:translateX(-4px)}75%{transform:translateX(4px)}}
.exp{margin:14px 0 10px;padding:11px 14px;border-left:3px solid var(--acc);background:var(--card2);border-radius:0 8px 8px 0;font-size:13.5px}
.track{margin:20px 0 8px;text-transform:uppercase;letter-spacing:.07em;font-size:11.5px;color:var(--mut);font-weight:600}
.mrow{display:grid;grid-template-columns:minmax(0,1fr) 150px 110px 40px;gap:8px;margin-bottom:8px}.rrow{display:grid;grid-template-columns:1fr 110px 140px 40px;gap:8px;margin-bottom:8px}
.palette{display:flex;gap:8px}.sw{width:24px;height:24px;border-radius:50%;cursor:pointer;border:2px solid var(--card);box-shadow:0 0 0 1px var(--line2);transition:transform .12s}.sw:hover{transform:scale(1.12)}
.savebar{position:sticky;bottom:0;padding:12px 0;display:flex;gap:10px;align-items:center;background:var(--bg)}
#toasts{position:fixed;right:20px;bottom:20px;z-index:50;display:flex;flex-direction:column;gap:8px}
.toast{padding:10px 14px;border-radius:10px;background:var(--card);border:1px solid var(--line);box-shadow:0 8px 24px rgba(0,0,0,.18);font-size:13px;animation:rise .2s;transition:.35s}.toast.out{opacity:0;transform:translateY(6px)}.toast.err{border-color:var(--bad)}
#auth{height:100vh;display:grid;place-items:center;background:var(--bg)}
.authcard{width:360px;border-radius:14px;padding:30px 28px;text-align:center}
.appicon{width:68px;height:68px;margin:0 auto;border-radius:16px;display:grid;place-items:center;font-size:36px;background:linear-gradient(180deg,color-mix(in srgb,var(--acc) 70%,#fff),var(--acc));box-shadow:0 6px 16px rgba(0,0,0,.25),inset 0 1px 0 rgba(255,255,255,.35)}.authcard h1{font-size:20px;margin:10px 0 4px;font-weight:700;letter-spacing:-.2px}.authcard form{display:flex;flex-direction:column;gap:9px;margin-top:18px}.authcard button{padding:9px}
.err{color:var(--bad);font-size:12.5px;min-height:18px}
.confetti{position:fixed;top:-12px;width:8px;height:12px;z-index:60;border-radius:2px;animation:fall linear forwards;pointer-events:none}@keyframes fall{to{transform:translateY(105vh) rotate(720deg)}}
.pill{padding:6px 14px;border-radius:20px;font-weight:600;font-size:13px;font-variant-numeric:tabular-nums}
.bigwrap{position:relative;width:300px;height:300px;margin:12px auto}.bigwrap svg{position:absolute;inset:0}
.bigcenter{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;text-align:center;padding:0 40px}
.bigtime{font-size:60px;font-weight:200;font-variant-numeric:tabular-nums;letter-spacing:1px}
.hitme{margin-top:8px;font-size:12px;font-weight:500;padding:7px 12px;border-radius:12px;line-height:1.4}
#bigring{transition:stroke-dashoffset 1s linear}
.stepper{display:grid;grid-template-columns:1fr auto 130px;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid var(--line)}.stepper:last-child{border:0}
.stepctl{display:flex;align-items:center;gap:10px}.stepctl b{min-width:44px;text-align:center;font-size:20px;font-weight:600;font-variant-numeric:tabular-nums}.stepctl button{width:30px;height:30px;padding:0;border-radius:50%;font-size:16px}
.tabs{display:flex;gap:24px;border-bottom:1px solid var(--line);margin:6px 0 14px}.tabs div{padding:9px 2px;cursor:pointer;color:var(--mut);font-weight:500}.tabs div.on{color:var(--text);border-bottom:2px solid var(--acc)}
.bars{display:flex;align-items:flex-end;gap:6px;height:210px;padding-top:18px}
.barcol{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;min-width:0}
.bar2{width:100%;max-width:34px;border-radius:4px 4px 2px 2px;background:var(--acc);transition:height .5s}
.barval{font-size:11px;color:var(--mut);margin-bottom:4px;white-space:nowrap}.barlbl{font-size:11px;color:var(--mut);margin-top:6px;white-space:nowrap}
.hbar{display:grid;grid-template-columns:120px 1fr 110px;gap:10px;align-items:center;margin:9px 0;font-size:13px}.track2{height:8px;background:var(--card2);border-radius:8px;overflow:hidden}.track2 i{display:block;height:100%;background:var(--acc)}
.dayhdr{color:var(--text);font-weight:600;margin:18px 0 4px}.dayhdr:first-child{margin-top:0}
.srow{display:grid;grid-template-columns:62px 1fr auto auto;gap:12px;align-items:center;padding:10px 4px;border-bottom:1px solid var(--line);font-size:13.5px}.srow:last-child{border:0}
.tag2{font-size:11.5px;padding:2px 8px;border-radius:10px;background:var(--card2);border:1px solid var(--line);color:var(--mut)}
.fab{position:fixed;right:36px;bottom:36px;width:52px;height:52px;border-radius:50%;font-size:26px;padding:0;box-shadow:0 6px 18px rgba(0,0,0,.25);z-index:20}
.appicon{display:inline-grid;place-items:center;width:22px;height:22px;border-radius:6px;background:linear-gradient(180deg,#5e5ce6,#0a84ff);margin-right:9px;vertical-align:-5px}
.brand{display:flex;align-items:center}
.sq{display:inline-grid;place-items:center;flex:none;box-shadow:inset 0 0 0 .5px rgba(0,0,0,.08)}
.nav{gap:9px;padding:5px 8px}.nav .sq{margin-left:-1px}.navgap{height:12px}
.emoji{display:none}
.me{display:flex;align-items:center;gap:7px;color:var(--text);font-size:12.5px}
.miniav{width:22px;height:22px;border-radius:50%;background:linear-gradient(180deg,#a1a1a6,#6e6e73);color:#fff;display:grid;place-items:center;font-size:11px;font-weight:600}
#ptitle{font-size:15px;font-weight:700;min-width:120px}
#nowpill{text-align:center}
#clock{font-size:13px;font-weight:600;color:var(--mut);min-width:80px;text-align:right}
.lock{display:flex;flex-direction:column;align-items:center;gap:8px;width:300px;animation:rise .3s ease-out}
.avatar{width:96px;height:96px;border-radius:50%;background:linear-gradient(180deg,#a1a1a6,#6e6e73);display:grid;place-items:center;box-shadow:0 6px 20px rgba(0,0,0,.25);margin-bottom:6px;overflow:hidden}
.avatar svg{margin-top:16px}
.lockname{font-size:21px;font-weight:600;letter-spacing:-.2px}
.lockhint{font-size:12.5px;color:var(--mut);text-align:center;max-width:280px}
.lockform{display:flex;flex-direction:column;gap:9px;width:100%;align-items:center;margin-top:12px}
.pillin{width:250px;border-radius:20px;padding:8px 16px;text-align:center;background:var(--card2);border:1px solid var(--line)}
.pwrow{position:relative;width:250px}.pwrow .pillin{width:100%;padding-right:42px}
.go{position:absolute;right:4px;top:50%;transform:translateY(-50%);width:28px;height:28px;border-radius:50%;padding:0;display:grid;place-items:center;background:var(--card);color:var(--text);border:1px solid var(--line2)}
.pillbtn{width:250px;border-radius:20px;padding:8px 16px;margin-top:2px}
.lockform .err{text-align:center;max-width:270px}
::-webkit-scrollbar{width:10px}::-webkit-scrollbar-thumb{background:var(--line2);border-radius:10px;border:3px solid transparent;background-clip:content-box}
/* ---- macOS Sonoma vibrancy layer (Nov 9) ---- */
[data-theme=dark]{--wall:radial-gradient(1100px 760px at 12% 8%,#4c3bd4 0%,transparent 62%),radial-gradient(1000px 700px at 88% 92%,#0f7fc4 0%,transparent 58%),radial-gradient(900px 620px at 62% 30%,#9b2fa8 0%,transparent 60%),radial-gradient(700px 500px at 30% 85%,#0e8f7a 0%,transparent 60%),#0b0d1c;--sidebg:rgba(30,28,48,.45);--mainbg:rgba(14,14,26,.30);--card:rgba(36,34,58,.55);--card2:rgba(80,78,110,.40);--hl:rgba(255,255,255,.10);--line:rgba(255,255,255,.10)}
[data-theme=dark] .glass:not(#side):not(#top):not(.face){backdrop-filter:blur(22px) saturate(160%);-webkit-backdrop-filter:blur(22px) saturate(160%)}
[data-theme=light]{--wall:radial-gradient(1100px 760px at 12% 8%,#c7d2fe 0%,transparent 62%),radial-gradient(1000px 700px at 88% 92%,#bae6fd 0%,transparent 58%),radial-gradient(900px 620px at 62% 28%,#fbcfe8 0%,transparent 60%),#eef0f6;--sidebg:rgba(244,244,248,.50);--mainbg:rgba(250,250,252,.35);--card:rgba(255,255,255,.72);--card2:rgba(236,236,242,.70);--hl:rgba(255,255,255,.9)}
[data-theme=light] .glass:not(#side):not(#top):not(.face){backdrop-filter:blur(22px) saturate(160%);-webkit-backdrop-filter:blur(22px) saturate(160%)}
body{background:var(--wall);background-attachment:fixed}
#side{background:var(--sidebg)!important;backdrop-filter:blur(40px) saturate(180%);-webkit-backdrop-filter:blur(40px) saturate(180%)}
#mainwrap{background:var(--mainbg);backdrop-filter:blur(24px) saturate(140%);-webkit-backdrop-filter:blur(24px) saturate(140%)}
#top{background:transparent}
.glass{box-shadow:inset 0 1px 0 var(--hl),0 10px 28px rgba(0,0,0,.22),0 1px 3px rgba(0,0,0,.14)}
[data-theme=light] .glass{box-shadow:inset 0 1px 0 var(--hl),0 8px 24px rgba(30,40,90,.08),0 1px 2px rgba(0,0,0,.05)}
#side.glass,#top.glass{box-shadow:none}
.card,.hero{border-radius:14px}
.hero{background:linear-gradient(135deg,color-mix(in srgb,var(--acc) 26%,var(--card)) 0%,var(--card) 62%)!important}
button{background:linear-gradient(180deg,color-mix(in srgb,var(--acc) 82%,#fff),var(--acc));box-shadow:inset 0 1px 0 rgba(255,255,255,.2),0 1px 2px rgba(0,0,0,.25)}
button.ghost{background:var(--card2);box-shadow:inset 0 1px 0 var(--hl),0 1px 2px rgba(0,0,0,.12)}
button.icon,.seg button{background:transparent;box-shadow:none}
.seg button.on{background:var(--segon);box-shadow:0 1px 3px rgba(0,0,0,.28)}
.nav.on{background:linear-gradient(180deg,color-mix(in srgb,var(--acc) 92%,#fff),var(--acc));box-shadow:0 1px 3px rgba(0,0,0,.25)}
.clickable:hover{transform:translateY(-1px);box-shadow:inset 0 1px 0 var(--hl),0 14px 32px rgba(0,0,0,.26)}
.sq{box-shadow:inset 0 1px 0 rgba(255,255,255,.25),0 1px 2px rgba(0,0,0,.25)}
#qcard{position:fixed;left:50%;bottom:34px;transform:translate(-50%,30px);opacity:0;pointer-events:none;z-index:9997;max-width:520px;padding:16px 22px;border-radius:18px;
  background:linear-gradient(135deg,rgba(94,92,230,.96),rgba(191,90,242,.94));color:#fff;box-shadow:0 18px 50px rgba(0,0,0,.35);text-align:center;transition:opacity .3s,transform .35s cubic-bezier(.2,.9,.3,1.3)}
#qcard.show{opacity:1;transform:translate(-50%,0)}#qcard .qicon{font-size:26px}#qcard .qtext{font-size:16px;font-weight:600;line-height:1.4;margin:4px 0 6px}#qcard .qmeta{font-size:12px;opacity:.85}
.updbar{position:fixed;top:14px;left:50%;transform:translateX(-50%);z-index:9998;display:flex;align-items:center;gap:10px;padding:10px 14px;border-radius:16px;font-weight:600;font-size:13px}
.restartov{position:fixed;inset:0;z-index:9999;display:grid;place-items:center;background:rgba(0,0,0,.35);backdrop-filter:blur(6px)}
.restartov .card{text-align:center;padding:26px 34px}.restartov .spin{font-size:34px;animation:rspin 1s linear infinite;margin-bottom:8px}
@keyframes rspin{to{transform:rotate(360deg)}}
.fpbtn{margin:14px auto 0;display:flex;align-items:center;gap:8px;padding:10px 20px;border-radius:999px;border:1px solid rgba(255,255,255,.35);background:rgba(255,255,255,.14);color:#fff;font-weight:600;font-size:14px;backdrop-filter:blur(14px);cursor:pointer;transition:transform .15s,background .15s}
.fpbtn:hover{transform:translateY(-2px);background:rgba(255,255,255,.24)}.fpic{font-size:18px}
#auth{background:transparent;position:relative;z-index:1;display:flex;flex-direction:column;align-items:center;justify-content:space-between;padding:9vh 0 7vh;color:#fff}
#auth[hidden]{display:none!important}
.lkclock{text-align:center;animation:rise .4s ease-out;text-shadow:0 2px 18px rgba(0,0,0,.25)}
.lkdate{font-size:22px;font-weight:600;letter-spacing:.2px;opacity:.92}
.lktime{font-size:112px;font-weight:700;letter-spacing:-3px;line-height:1.02;font-variant-numeric:tabular-nums;background:linear-gradient(180deg,#fff,rgba(255,255,255,.72));-webkit-background-clip:text;background-clip:text;color:transparent}
.lkgreet{font-size:14px;opacity:.75;margin-top:6px}
#auth .lock{color:#fff}
#auth .avatar{width:84px;height:84px;background:linear-gradient(160deg,color-mix(in srgb,var(--acc) 75%,#fff),var(--acc2));box-shadow:0 8px 28px rgba(0,0,0,.35),0 0 0 3px rgba(255,255,255,.18);font-size:34px;font-weight:600;color:#fff}
#auth .lockname{font-size:19px;text-shadow:0 1px 8px rgba(0,0,0,.3)}
#auth .lockhint{color:rgba(255,255,255,.7)}
#auth .lockhint code{color:#fff}
#auth .pillin{color:#fff}#auth .pillin::placeholder{color:rgba(255,255,255,.65)}
#auth .go{background:rgba(255,255,255,.22);color:#fff;border-color:rgba(255,255,255,.3)}
.shake{animation:shake .35s}@keyframes shake{20%,60%{transform:translateX(-8px)}40%,80%{transform:translateX(8px)}}
[data-theme=light] #auth,[data-theme=light] #auth .lock{color:#1d1d1f}
[data-theme=light] .lktime{background:linear-gradient(180deg,#1d1d1f,rgba(29,29,31,.7));-webkit-background-clip:text;background-clip:text}
[data-theme=light] #auth .lockhint{color:rgba(0,0,0,.55)}[data-theme=light] #auth .lockhint code{color:#1d1d1f}
[data-theme=light] #auth .pillin{color:#1d1d1f}[data-theme=light] #auth .pillin::placeholder{color:rgba(0,0,0,.45)}
[data-theme=light] #auth .go{background:rgba(0,0,0,.08);color:#1d1d1f;border-color:rgba(0,0,0,.12)}
#app{position:relative;z-index:1}
/* ---- hover-forward interactions on every page (Nov 25, his ask) ---- */
.glass.card,.hero,details.sec,.mcard,.chip,.gapchip,.nav,.srow,.legend{transition:transform .22s cubic-bezier(.2,.8,.2,1),box-shadow .22s,border-color .22s,background .22s}
.glass.card:not(:focus-within):hover,.hero:hover{transform:translateY(-3px);box-shadow:inset 0 1px 0 var(--hl),0 18px 40px rgba(0,0,0,.32),0 0 0 1px color-mix(in srgb,var(--acc) 35%,transparent);z-index:2;position:relative}
.clickable,[data-go]{cursor:pointer;position:relative}
.glass.card.clickable:hover,.glass.card[data-go]:hover,.hero[data-go]:hover{transform:translateY(-4px);box-shadow:0 22px 48px rgba(0,0,0,.38),0 0 0 2px color-mix(in srgb,var(--acc) 60%,transparent),0 0 28px color-mix(in srgb,var(--acc) 35%,transparent)}
.clickable::after,[data-go]::after{content:"→";position:absolute;right:14px;bottom:10px;font-size:16px;font-weight:700;color:var(--acc);opacity:0;transform:translateX(-6px);transition:.22s}
.clickable:hover::after,[data-go]:hover::after{opacity:1;transform:none}
.glass.card:active,.hero:active,.chip:active{transform:translateY(-1px)!important}
details.sec:hover{transform:translateX(4px)}details.sec[open]:hover{transform:none}
.mcard:hover{transform:translateX(4px)!important}
.chip:hover,.gapchip:hover{transform:translateY(-2px);box-shadow:0 6px 16px rgba(0,0,0,.25)}
.nav:hover:not(.on){transform:translateX(5px)}
.srow:hover{background:var(--hl);transform:translateX(4px)}
.stat .sq,.stat .ringwrap,.stat .bigemo{transition:transform .25s}.glass.card:hover .sq,.glass.card:hover .ringwrap,.glass.card:hover .bigemo{transform:scale(1.08) rotate(-3deg)}
.dgh{margin:18px 0 8px}.dggrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:14px}
button.dgc{display:flex;flex-direction:column;gap:8px;text-align:left;padding:10px;margin:0;color:var(--text);white-space:normal;font-weight:400;align-items:stretch}.dgc img{width:100%;aspect-ratio:16/9;object-fit:contain;background:#fff;border-radius:8px}
.dgbox{position:fixed;inset:0;z-index:900;background:rgba(10,12,18,.94);display:flex;flex-direction:column;gap:10px;padding:14px;color:#fff;outline:none}.dgtop{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.dgtop b{font-size:17px;margin-right:auto}.dgtop .ghost,.dgcap .ghost{color:#fff;background:rgba(255,255,255,.14);border-color:rgba(255,255,255,.25)}
.dgimg{flex:1;min-height:0;overflow:auto;display:flex}.dgimg img{margin:auto;max-width:100%;max-height:100%;background:#fff;border-radius:10px}.dgimg:not(.big) img{width:100%;height:100%;object-fit:contain;background:transparent}.dgimg.big img{max-width:none;max-height:none;width:1900px}.dgcap{font-size:15px;line-height:1.5;max-width:1000px;margin:0 auto}.dgcap span{opacity:.6}
@media (prefers-reduced-motion:reduce){.glass.card,.hero,details.sec,.mcard,.chip,.nav,.srow{transition:none!important;transform:none!important}}
.agenda{margin-bottom:14px}.agrow{border-top:1px solid var(--line);padding:2px 0}.agrow:first-of-type{border-top:0}
.agrow>summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:44px 210px 1fr;gap:12px;align-items:center;padding:10px 6px;border-radius:10px}
.agrow>summary::-webkit-details-marker{display:none}.agrow>summary:hover{background:var(--hl)}
.pbadge{font-size:11.5px;font-weight:800;text-align:center;padding:3px 0;border-radius:8px;background:var(--card2)}
.pbadge.p1{background:rgba(255,69,58,.2);color:#ff6961}.pbadge.p2{background:rgba(48,209,88,.18);color:#30d158}.pbadge.p3{background:rgba(10,132,255,.2);color:#64a8ff}
.agrow>summary{grid-template-columns:70px 230px 1fr auto auto}
.agtime{font-size:12.5px;color:var(--text);background:var(--card2);padding:4px 10px;border-radius:20px;justify-self:start}
.agplan{font-size:15px;font-weight:700;line-height:1.4}
.agplan strong{color:var(--acc)}
.aghow{margin:2px 10px 14px 88px;padding:0;list-style:none;counter-reset:st;display:flex;flex-direction:column;gap:7px}
.aghow li{counter-increment:st;position:relative;padding:8px 12px 8px 40px;border-radius:10px;background:var(--card2);font-size:13.5px;line-height:1.6}
.aghow li::before{content:counter(st);position:absolute;left:10px;top:8px;width:20px;height:20px;border-radius:50%;display:grid;place-items:center;font-size:11px;font-weight:800;background:var(--acc);color:#fff}
.aghow strong{color:#ffd60a}[data-theme=light] .aghow strong{color:#b25000}
.aghow code{background:rgba(94,92,230,.25);padding:1px 6px;border-radius:5px}
.hc{display:inline-block;padding:0 7px;border-radius:12px;font-size:12px;font-weight:700;margin:0 1px;white-space:nowrap}
.hc-time{background:rgba(10,132,255,.22);color:#64a8ff}.hc-dur{background:rgba(255,159,10,.2);color:#ffb340}
.hc-speed{background:rgba(191,90,242,.22);color:#d18cff}.hc-log{background:rgba(48,209,88,.18);color:#30d158}
.hc-log code{background:transparent;color:inherit}
#reportbtn{padding:5px 11px;font-size:12.5px;white-space:nowrap}
.repcard{max-width:560px}.repwhere{background:var(--card2);border-radius:10px;padding:8px 12px;margin:6px 0 10px;text-align:left}
.repkinds{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}.repcard textarea{width:100%;min-height:90px;border-radius:10px;padding:10px 12px;font:inherit;background:var(--field);color:var(--text);border:1px solid var(--line2);resize:vertical}
.replist{margin-top:12px;text-align:left;border-top:1px solid var(--line);padding-top:8px;max-height:180px;overflow:auto}.repitem{font-size:12.5px;padding:3px 0}.repitem.done{opacity:.6}
.mdtabs{max-width:320px;margin:0 0 12px}.dadd{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.dadd input{flex:1;min-width:260px}
.dcard .dq{font-size:15.5px;font-weight:600;margin-bottom:6px}.dcard details summary{cursor:pointer;color:var(--acc);font-weight:600;margin:4px 0}.dcard .da,.dcard .dex{margin:6px 0}
.dcard.solved{opacity:.7;border-left:4px solid #30d158}.dcard.revisit{border-left:4px solid #ffd60a}.dact{margin:8px 0 0;align-items:center}
.noisebar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;max-width:720px;margin:10px auto}.noisebar input[type=range]{width:120px;accent-color:var(--acc)}
.qclock{display:inline-block;margin-left:8px;padding:2px 10px;border-radius:999px;background:var(--card2);font-weight:700;font-variant-numeric:tabular-nums}.qclock.hot{background:rgba(255,69,58,.25);color:#ff6961}
#tipbox{position:fixed;z-index:10000;max-width:340px;padding:8px 12px;border-radius:10px;font-size:12.5px;line-height:1.45;pointer-events:none;opacity:0;transform:translateY(-3px);
  background:rgba(30,30,46,.97);color:#f5f5f7;border:1px solid rgba(255,255,255,.18);box-shadow:0 10px 30px rgba(0,0,0,.45);transition:opacity .12s,transform .12s}
#tipbox.show{opacity:1;transform:none}[data-theme=light] #tipbox{background:rgba(255,255,255,.98);color:#1d1d1f;border-color:rgba(0,0,0,.12)}
.priv{border-radius:5px;transition:all .15s}body:not(.reveal) .priv:not(.peek){color:transparent!important;background:repeating-linear-gradient(90deg,var(--mut) 0 6px,transparent 6px 9px);background-size:auto 3px;background-repeat:repeat-x;background-position:0 60%;
  user-select:none;-webkit-text-fill-color:transparent}
body:not(.reveal) .priv:not(.peek)::selection{background:transparent}
#privbtn{padding:5px 11px;font-size:12.5px;white-space:nowrap}#privbtn.on{background:rgba(255,159,10,.2);color:#ffb340}
#ytbox{position:fixed;left:240px;bottom:14px;z-index:9000;width:300px;border-radius:14px;padding:6px 8px 8px;box-shadow:0 12px 30px rgba(0,0,0,.4)}
#ytbox iframe{width:100%;height:160px;border:0;border-radius:10px}#ytbox.min iframe{height:0}#ytbox .ythead{display:flex;justify-content:space-between;align-items:center;font-size:12px;font-weight:600;padding:2px 4px 6px}
#botbtn{position:fixed;right:22px;bottom:22px;z-index:60;width:54px;height:54px;padding:0;border-radius:50%;font-size:26px;line-height:1;background:linear-gradient(145deg,#8e8cff,#5e5ce6);box-shadow:0 10px 28px rgba(0,0,0,.4);transition:transform .15s;cursor:grab;touch-action:none;user-select:none;animation:botf 5s ease-in-out infinite}
@keyframes botf{0%,100%{translate:0 0}25%{translate:3px -5px}50%{translate:0 -9px}75%{translate:-3px -4px}}
#botbtn:hover,#botbtn.open{animation-play-state:paused}#botbtn:hover{transform:scale(1.07)}#botbtn.drag{cursor:grabbing;transform:scale(1.14);animation:none;transition:none}@media(prefers-reduced-motion:reduce){#botbtn{animation:none}}
#botbtn.busy{animation:botp 1.4s ease-in-out infinite,botf 5s ease-in-out infinite}@keyframes botp{50%{box-shadow:0 0 0 9px rgba(142,140,255,.25)}}@media(prefers-reduced-motion:reduce){#botbtn.busy{animation:none;outline:3px solid #8e8cff}}
#toasts{bottom:92px}
[data-theme=dark]{--botbg:rgba(30,30,40,.96)}[data-theme=light]{--botbg:rgba(252,252,254,.97)}
#botpanel{position:fixed;right:22px;bottom:88px;z-index:61;width:min(420px,calc(100vw - 44px));height:min(600px,calc(100vh - 120px));display:flex;flex-direction:column;border-radius:18px;overflow:hidden;background:var(--card);box-shadow:0 20px 60px rgba(0,0,0,.5)}
.bhead{display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid var(--line)}.bhead b{white-space:nowrap}.bhead .icon{color:var(--text)}.bhead .seg{margin-left:auto}.bhead .seg button{white-space:nowrap;padding:5px 10px}#botgo{flex:none;height:40px;padding:0 16px;border-radius:12px;white-space:nowrap}#botpanel.glass{background:var(--botbg)}
#botlist{flex:1;overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:10px}.bmsg{max-width:92%;padding:9px 12px;border-radius:14px;font-size:13.5px;line-height:1.5;overflow-wrap:anywhere}
.bmsg.me{align-self:flex-end;background:#5e5ce6;color:#fff;white-space:pre-wrap}.bmsg.ai{align-self:flex-start;background:var(--card2)}.btxt>:first-child{margin-top:0}.btxt>:last-child{margin-bottom:0}.btxt pre{overflow-x:auto;padding:8px;border-radius:8px;background:var(--field)}.btxt table{display:block;overflow-x:auto}
.bsteps,.bwait,.bnote{font-size:12px;color:var(--mut);margin-bottom:4px}.berr{font-size:12.5px;color:var(--bad)}.bhello{display:flex;flex-direction:column;gap:8px;align-items:flex-start}
.bfoot{display:flex;gap:8px;padding:10px 12px;border-top:1px solid var(--line)}.bfoot{align-items:flex-end}.bfoot textarea{flex:1;min-width:0;min-height:40px;height:40px;max-height:130px;line-height:1.45;resize:none;font:inherit;font-size:13.5px;border-radius:12px;padding:9px 12px;background:var(--field);color:var(--text);border:1px solid var(--line2)}
.cd{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--warn);white-space:nowrap;line-height:1.3}
.qdots{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 12px}.qdot{width:30px;height:30px;padding:0;border-radius:9px;font-size:12px;font-weight:700;background:var(--card2);color:var(--text);border:1px solid var(--line)}
.qdot.cur{outline:2px solid var(--acc);outline-offset:1px}.qdot.ok{background:rgba(48,209,88,.25);color:#30d158}.qdot.bad{background:rgba(255,69,58,.22);color:#ff6961}.qdot.skip{background:rgba(255,214,10,.2);color:#ffd60a}
.qnav{justify-content:space-between;margin-top:14px}.qnav #next{margin-left:auto}
.swrow{display:flex;gap:10px;align-items:center;margin:8px 0;cursor:pointer}
/* 🔘 standard on/off switch: every .swrow checkbox renders as a toggle (role=switch for screen readers) */
.swrow input[type=checkbox]{appearance:none;-webkit-appearance:none;flex:none;width:40px;height:23px;border-radius:999px;background:var(--card2);border:1px solid var(--line2);position:relative;cursor:pointer;transition:background .18s,border-color .18s;margin:0}
.swrow input[type=checkbox]::after{content:'';position:absolute;top:2px;left:2px;width:17px;height:17px;border-radius:50%;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.35);transition:transform .18s}
.swrow input[type=checkbox]:checked{background:var(--ok);border-color:var(--ok)}.swrow input[type=checkbox]:checked::after{transform:translateX(17px)}
.swrow input[type=checkbox]:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.swrow .swstate{font-size:11.5px;font-weight:700;color:var(--mut);min-width:24px}.swrow input:checked~.swstate{color:var(--ok)}
.chipck{cursor:pointer}.chipck input{display:none}.chipck span{display:inline-block;padding:5px 11px;border-radius:999px;background:var(--card2);border:1px solid var(--line);font-size:12.5px;font-weight:600}
.chipck input:checked+span{background:var(--acc);color:#fff;border-color:var(--acc)}
.agstep{display:flex;gap:10px;align-items:flex-start}.agtxt{flex:1}
.agck{position:relative;flex:none;cursor:pointer;margin-top:1px}.agck input{position:absolute;opacity:0;width:0;height:0}
.agbox{display:grid;place-items:center;width:20px;height:20px;border-radius:6px;border:2px solid var(--line2);background:var(--field);transition:all .15s}
.agck:hover .agbox{border-color:var(--acc)}.agck input:checked+.agbox{background:var(--ok);border-color:var(--ok)}.agck input:checked+.agbox::after{content:'✓';color:#fff;font-weight:800;font-size:13px}
.agstep.ticked .agtxt{opacity:.5;text-decoration:line-through;text-decoration-color:rgba(48,209,88,.7)}
.agcount{font-size:12px;font-weight:700;padding:3px 9px;border-radius:999px;background:var(--card2);white-space:nowrap}.agcount.ok{background:rgba(48,209,88,.18);color:#30d158}.agcount.part{background:rgba(255,214,10,.16);color:#ffd60a}
.agrm{font-size:13px}.agrow.agdone>summary .agplan{opacity:.6}
.agfoot{display:flex;gap:10px;align-items:flex-start;margin:6px 0 10px 50px}.agfoot .agall{flex:none;padding:7px 12px;font-size:12.5px}
.agnote{flex:1;min-height:34px;resize:none;border-radius:10px;padding:8px 12px;font:inherit;font-size:13px;background:var(--field);color:var(--text);border:1px solid var(--line2)}
.agnote:focus{outline:none;border-color:var(--acc)}
.agrow.p1{border-left:4px solid #ff453a;padding-left:4px;background:linear-gradient(90deg,rgba(255,69,58,.08),transparent 40%)}
.agrow.p2{border-left:4px solid #30d158;padding-left:4px}.agrow.p3{border-left:4px solid #0a84ff;padding-left:4px}
.tipcard{width:520px;text-align:left}.tipcard .popicon,.tipcard .poptitle{text-align:center}
.tiprow{margin-top:12px;padding:10px 12px;border-radius:12px;background:var(--card2)}.tiphead{font-size:12px;font-weight:700;color:var(--mut);margin-bottom:3px}.tiptext{font-size:14px;line-height:1.5}
.tipbar{max-width:640px;margin:14px auto 0;display:flex;align-items:center;gap:12px;font-size:14px;line-height:1.45}.tipbar #tipline{flex:1}
.tipbadge{white-space:nowrap;font-size:11.5px;font-weight:700;padding:3px 10px;border-radius:20px;background:color-mix(in srgb,var(--acc) 22%,transparent);color:var(--acc)}
.popmsg{white-space:pre-line}
/* ---- rich reader / mistakes / notes / stats (Nov 25) ---- */
.doctitle{font-size:20px;font-weight:700;margin:4px 0 10px}
.mapviz{margin:10px 0 14px}.mapscroll{overflow:auto;max-height:78vh;margin-top:10px;padding:6px;border-radius:12px;background:rgba(255,255,255,.03)}
[data-theme=light] .mapscroll{background:rgba(0,0,0,.02)}
#tfloat{position:fixed;right:22px;bottom:22px;z-index:40;display:flex;align-items:center;gap:12px;padding:10px 12px 10px 14px;border-radius:18px;background:var(--card);border:1px solid var(--line);box-shadow:0 12px 32px rgba(0,0,0,.35);backdrop-filter:blur(22px);-webkit-backdrop-filter:blur(22px)}
#tfloat[hidden]{display:none!important}
#tfloat.mini{padding:0;border-radius:50%;width:74px;height:74px;justify-content:center;border-width:2px}
.tf-bubble{width:100%;height:100%;border-radius:50%;display:flex;flex-direction:column;align-items:center;justify-content:center;cursor:pointer;line-height:1.05}
.tf-bemo{font-size:16px}.tf-bt{font-size:14px;font-weight:800;font-variant-numeric:tabular-nums}
#tfloat.mini.run{animation:breathe 3s ease-in-out infinite}@keyframes breathe{50%{box-shadow:0 0 0 6px color-mix(in srgb,var(--acc) 22%,transparent),0 12px 32px rgba(0,0,0,.35)}}
#tfloat{cursor:grab;touch-action:none;user-select:none}#tfloat.dragging{cursor:grabbing;opacity:.9;box-shadow:0 18px 44px rgba(0,0,0,.5)}
#tfloat .tf-main{display:flex;align-items:center;gap:10px;cursor:pointer}.tf-emo{font-size:22px}
#tfloat .tf-time{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums;line-height:1.1}
#tfloat .tf-lbl{font-size:11.5px;color:var(--mut);max-width:190px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#tfloat .tf-btns{display:flex;gap:6px}#tfloat .tf-btns button{padding:7px 11px;border-radius:12px;font-size:13px;font-weight:700}
#tfloat.run{border-color:color-mix(in srgb,var(--acc) 55%,transparent)}#tfloat.brk{border-color:rgba(48,209,88,.6)}
#tfloat.last5{border-color:#ff9f0a;box-shadow:0 0 0 3px rgba(255,159,10,.25),0 12px 32px rgba(0,0,0,.35)}
#tfloat .hot,.hotext{background:linear-gradient(180deg,#ffb340,#ff9f0a)!important;color:#1d1d1f!important;animation:pulse 1.6s infinite}
@keyframes pulse{50%{transform:scale(1.06)}}
.fab{bottom:110px}
.partbtn{background:linear-gradient(180deg,#ffe066,#ffd60a)!important;color:#1d1d1f!important}
.stepin{width:64px;text-align:center;font-size:18px;font-weight:700;padding:4px 6px;border-radius:10px}
.bubon{box-shadow:0 0 0 2px rgba(48,209,88,.55)!important}
.qbadge{font-size:11.5px;font-weight:800;padding:3px 10px;border-radius:20px;white-space:nowrap}
.qb-new{background:rgba(10,132,255,.2);color:#64a8ff}.qb-low{background:rgba(255,69,58,.2);color:#ff6961}
.qb-mid{background:rgba(255,214,10,.2);color:#ffd60a}.qb-good{background:rgba(48,209,88,.18);color:#30d158}
.qcard{border-top:3px solid transparent}.qcard.qs-new{border-top-color:#0a84ff}.qcard.qs-low{border-top-color:#ff453a}.qcard.qs-mid{border-top-color:#ffd60a}.qcard.qs-good{border-top-color:#30d158;opacity:.85}
.qgo{margin-top:12px;font-size:13px;font-weight:700;color:var(--acc)}
.tocsel{min-width:260px;max-width:420px;border-radius:20px;padding:8px 14px;font-weight:600;cursor:pointer}
.doctools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0 12px}.doctools .docsearch{flex:1;min-width:200px;max-width:380px;border-radius:20px;padding:8px 14px}
.toc{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 12px}.toc .chip{font-size:12px;padding:5px 10px}
details.sec{padding:0;margin-bottom:10px;overflow:hidden}details.sec>summary{list-style:none;cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:13px 18px;font-weight:650;font-size:15px}
details.sec>summary::-webkit-details-marker{display:none}details.sec>summary::after{content:"›";font-size:20px;color:var(--mut);transition:transform .2s;margin-left:6px}details.sec[open]>summary::after{transform:rotate(90deg)}
details.sec>summary:hover{background:var(--hl)}details.sec>.doc{padding:2px 18px 16px;border-top:1px solid var(--line)}
.sectitle{flex:1}.secmeta{font-size:11.5px;color:var(--mut);font-weight:500;white-space:nowrap}
.intro{margin-bottom:10px}
.doc table{font-size:13px}.doc td,.doc th{vertical-align:top}
.badge{display:inline-block;font-size:11.5px;font-weight:700;padding:2px 9px;border-radius:20px;white-space:nowrap}.badge.ok{background:rgba(48,209,88,.18);color:#30d158}.badge.bad{background:rgba(255,69,58,.18);color:#ff6961}
.bigemo{font-size:30px;width:46px;height:46px;display:grid;place-items:center;border-radius:12px;background:var(--card2)}
.mcard{margin-bottom:10px;border-left:4px solid var(--bad)}.mcard.closed{border-left-color:var(--ok);opacity:.92}
.mhead{display:flex;flex-wrap:wrap;gap:10px;align-items:center;font-size:12.5px;color:var(--mut)}.mhead .badge{margin-left:auto}.mctx{color:var(--text);font-weight:600}
.mgap{font-size:14.5px;line-height:1.5;margin:8px 0 6px}
.mcard details summary{cursor:pointer;color:var(--acc);font-size:13px;font-weight:600;margin-top:4px}.mfield{margin-top:8px;font-size:13.5px;line-height:1.5}.mfield b{display:block;font-size:12px;color:var(--mut);margin-bottom:2px}
.gapbox .gaplist{display:flex;flex-direction:column;gap:6px;padding:4px 16px 14px}
.gapchip{text-align:left;background:rgba(255,159,10,.12);border:1px solid rgba(255,159,10,.35);color:var(--text);box-shadow:none;border-radius:10px;padding:7px 11px;font-size:13px;font-weight:500}
.gapchip:hover{background:rgba(255,159,10,.22)}
.flash{animation:flash 2s}@keyframes flash{0%,60%{background:rgba(255,214,10,.35)}100%{background:transparent}}
.donutrow{display:flex;gap:18px;align-items:center;flex-wrap:wrap}.donutrow svg{transform:rotate(0)}.legend{display:flex;align-items:center;gap:7px;font-size:13px;margin:5px 0}.legend i{width:10px;height:10px;border-radius:3px;display:inline-block}
.emo{display:inline-block;margin-right:2px;font-style:normal;filter:saturate(1.15);transition:transform .2s}h1.page:hover .emo,h3:hover .emo{transform:scale(1.18) rotate(-6deg)}
#drpop{position:fixed;inset:0;z-index:80;display:grid;place-items:center;background:rgba(0,0,0,.35);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);animation:rise .2s}
#drpop[hidden]{display:none!important}
.popcard{width:360px;border-radius:18px;padding:26px 24px 20px;text-align:center;background:var(--card);border:1px solid var(--line);box-shadow:0 24px 60px rgba(0,0,0,.45)}
.popicon{font-size:40px;line-height:1;margin-bottom:8px}.poptitle{font-size:18px;font-weight:700;margin-bottom:6px}.popmsg{color:var(--mut);font-size:14px;line-height:1.45}
.popbtns{display:flex;gap:10px;justify-content:center;margin-top:18px}.popbtns button{min-width:110px;padding:9px 14px;border-radius:10px}
/* ---- sign-in button + wordmark (Nov 22) ---- */
#auth .go,[data-theme=light] #auth .go{width:34px;height:34px;right:3px;border:0;color:#fff;background:linear-gradient(145deg,color-mix(in srgb,var(--acc) 70%,#fff),var(--acc) 55%,var(--acc2));box-shadow:0 0 0 3px color-mix(in srgb,var(--acc) 30%,transparent),0 4px 14px color-mix(in srgb,var(--acc) 55%,transparent);transition:transform .15s,box-shadow .15s}
#auth .go:hover{transform:translateY(-50%) scale(1.1);box-shadow:0 0 0 5px color-mix(in srgb,var(--acc) 35%,transparent),0 6px 20px color-mix(in srgb,var(--acc) 70%,transparent)}
#auth .go:disabled{opacity:.6}
#auth .pwrow .pillin{padding-right:46px}
.enterhint{font-size:11.5px;opacity:.6;letter-spacing:.3px;margin-top:2px}.enterhint kbd{font-family:inherit;font-size:10.5px;padding:1px 6px;border-radius:5px;border:1px solid currentColor;opacity:.9}
.wordmark{display:flex;align-items:center;gap:12px;justify-content:center;margin-bottom:22px;animation:rise .5s ease-out}
.wm-logo{position:relative;width:44px;height:44px;border-radius:13px;display:grid;place-items:center;background:linear-gradient(145deg,#7c6cff 0%,#5e5ce6 40%,#0a84ff 100%);box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 6px 22px rgba(94,92,230,.55)}
.wm-logo::after{content:"";position:absolute;inset:0;border-radius:inherit;background:radial-gradient(circle at 30% 20%,rgba(255,255,255,.45),transparent 55%)}
.wm-logo .star{position:absolute;width:3px;height:3px;border-radius:50%;background:#fff;box-shadow:0 0 6px #fff}
.wm-text{font-size:26px;font-weight:300;letter-spacing:6px;text-transform:uppercase;background:linear-gradient(90deg,#fff 0%,#c9c2ff 45%,#8fd3ff 100%);-webkit-background-clip:text;background-clip:text;color:transparent;text-shadow:none}
.wm-text b{font-weight:700;letter-spacing:6px}
[data-theme=light] .wm-text{background:linear-gradient(90deg,#1d1d1f 0%,#5e5ce6 55%,#0a84ff 100%);-webkit-background-clip:text;background-clip:text}
.brand{gap:10px;padding:8px 10px 16px}
.brand .wm-logo{width:28px;height:28px;border-radius:8px;box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 3px 10px rgba(94,92,230,.45)}
.brand .wm-text{font-size:13px;letter-spacing:2.6px}.brand .wm-text b{letter-spacing:2.6px}
.pillin{background:rgba(255,255,255,.14);border-color:rgba(255,255,255,.22);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}
[data-theme=light] .pillin{background:rgba(255,255,255,.62);border-color:rgba(0,0,0,.08)}
.toast{backdrop-filter:blur(24px);-webkit-backdrop-filter:blur(24px)}
body::before{content:"";position:fixed;inset:-25%;background:var(--wall);z-index:0;pointer-events:none;animation:drift 45s ease-in-out infinite alternate;will-change:transform}
@keyframes drift{0%{transform:translate(0,0) rotate(0deg) scale(1)}50%{transform:translate(4%,-3%) rotate(9deg) scale(1.08)}100%{transform:translate(-3%,4%) rotate(-7deg) scale(1.04)}}
@media (prefers-reduced-motion:reduce){body::before{animation:none}}
</style></head><body>
<div id="auth" hidden></div>
<div id="app" hidden>
 <aside id="side" class="glass"><div class="brand"><span class="wm-logo"><svg viewBox="0 0 24 24" width="16" height="16" fill="#fff"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg></span><span class="wm-text"><b>Dream</b> Routine</span></div><div id="navlist"></div>
  <div class="sidefoot">
   <div id="sync"><span class="dot ok"></span>Synced <span id="synclbl"></span></div>
   <div class="row between" style="margin:0"><span class="me"><span class="miniav" id="whoav">A</span><span id="who"></span></span><button class="ghost" id="logout" style="padding:5px 10px;font-size:12px">Sign out</button></div>
  </div></aside>
 <div id="mainwrap"><header id="top" class="glass"><div id="ptitle"></div><div id="nowpill"></div><button class="ghost" id="reportbtn" title="Something wrong or unclear on this page? Report it — Claude fixes it">🚩 Report</button><div id="clock">--:--</div></header><main id="main"></main></div>
</div>
<div id="toasts"></div>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const md=t=>window.marked?marked.parse(t||''):'<pre>'+esc(t)+'</pre>';
const mdi=t=>window.marked?marked.parseInline(t||''):esc(t);
let S=null;
const STATE={view:'today',editing:false,fp:null,lastSync:0,blocks:[],fired:{},loops:[]};
/* 📌 remember where I was (his ask, Dec 15): last page, quiz course + status filter, flashcard deck/mode/position, mind map, note */
const UI_KEYS=['dgdeck','dgtopic','view','qc','qf','cards','mind','note','mtab','dc','df','qtimer','noise','stations'];
try{const u=JSON.parse(localStorage.getItem('dr_ui')||'{}');UI_KEYS.forEach(k=>{if(u[k]!=null)STATE[k]=u[k];});}catch(e){}
function uiSave(){try{const u={};UI_KEYS.forEach(k=>{if(STATE[k]!=null)u[k]=STATE[k];});localStorage.setItem('dr_ui',JSON.stringify(u));}catch(e){}}
/* 🏷️ hover info for course codes anywhere in the app (chips, decks, labels, mind maps) */
const COURSES={'az-700':'AZ-700 · Designing and Implementing Microsoft Azure Networking Solutions → Azure Network Engineer Associate',
  'az-400':'AZ-400 · Designing and Implementing Microsoft DevOps Solutions → DevOps Engineer Expert (passed Nov 17 2026)',
  'az-104':'AZ-104 · Microsoft Azure Administrator → Azure Administrator Associate',
  'az-900':'AZ-900 · Microsoft Azure Fundamentals','az-401':'AZ-401 · Agentic DevOps (successor to AZ-400)',
  'sc-100':'SC-100 · Microsoft Cybersecurity Architect (Expert)','sc-500':'SC-500 · Microsoft security exam (optional 2027 backlog)',
  'cka':'CKA · Certified Kubernetes Administrator (Linux Foundation / CNCF), hands-on exam',
  'ckad':'CKAD · Certified Kubernetes Application Developer','gh-300':'GH-300 · GitHub Copilot',
  'quiz-misses':'Questions you missed in quizzes — turned into cards automatically'};
function courseInfo(t){const m=String(t||'').toLowerCase().match(/\b(az-\d{3}|sc-\d{3}|gh-\d{3}|ckad|cka|quiz-misses)\b/);return m?COURSES[m[1]]:'';}
/* 🔒 privacy mode (his ask, Dec 16): hidden by default on every start; 🙈/👁 in the top bar shows them; Alt+click a value shows just that one.
   Hides money (₹ / Rs / INR / LPA / lakh amounts), salary-like lines and anything inside a `[[private: …]]` marker in the Markdown files. */
const PRIV_RE=/(₹\s?[\d,]+(?:\.\d+)?\s*(?:LPA|lpa|lakhs|lakh|crore|cr|k|K|L)?|\bRs\.?\s?[\d,]+(?:\.\d+)?|\bINR\s?[\d,]+(?:\.\d+)?|\b\d+(?:\.\d+)?\s?(?:LPA|lpa|lakhs?\b|lakh per annum))/g;
function maskPrivate(root){if(!root)return;const w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,{acceptNode:n=>{const p=n.parentElement;
    if(!p||p.closest('.priv,script,style,textarea,input,#tipbox,code.nopriv'))return NodeFilter.FILTER_REJECT;PRIV_RE.lastIndex=0;return PRIV_RE.test(n.nodeValue)||(STATE.view==='doc:05-Money-Plan.md'&&/\b\d{1,3}(?:,\d{2,3})+\b|\b\d{4,}\b/.test(n.nodeValue))||/\[\[private:/.test(n.nodeValue)?NodeFilter.FILTER_ACCEPT:NodeFilter.FILTER_SKIP;}});
  const list=[];while(w.nextNode())list.push(w.currentNode);
  list.forEach(n=>{const frag=document.createDocumentFragment();let txt=n.nodeValue;
    txt.split(/(\[\[private:[^\]]*\]\])/).forEach(part=>{const pm=part.match(/^\[\[private:([^\]]*)\]\]$/);
      if(pm){const sp=document.createElement('span');sp.className='priv';sp.textContent=pm[1].trim();frag.appendChild(sp);return;}
      const RE=STATE.view==='doc:05-Money-Plan.md'?new RegExp(PRIV_RE.source+'|\\b\\d{1,3}(?:,\\d{2,3})+\\b|\\b\\d{4,}\\b','g'):PRIV_RE;  /* Money page: every big number too */
      let last=0;RE.lastIndex=0;let mm;while((mm=RE.exec(part))){if(mm.index>last)frag.appendChild(document.createTextNode(part.slice(last,mm.index)));
        const sp=document.createElement('span');sp.className='priv';sp.textContent=mm[0];frag.appendChild(sp);last=mm.index+mm[0].length;if(!mm[0])RE.lastIndex++;}
      if(last<part.length)frag.appendChild(document.createTextNode(part.slice(last)));});
    n.parentNode.replaceChild(frag,n);});}
function setReveal(on){STATE.reveal=!!on;document.body.classList.toggle('reveal',STATE.reveal);const b=$('#s-priv');if(b)b.checked=!STATE.reveal;
  if(b){b.textContent=STATE.reveal?'👁 Shown':'🙈 Hidden';b.classList.toggle('on',STATE.reveal);}}
document.addEventListener('click',e=>{const p=e.target.closest&&e.target.closest('.priv');if(p&&e.altKey){p.classList.toggle('peek');e.preventDefault();}},true);
/* 💬 our own tooltip: native "title" boxes render as an unreadable black box in the app window */
(function(){const tip=document.createElement('div');tip.id='tipbox';document.addEventListener('DOMContentLoaded',()=>document.body.appendChild(tip));
  let cur=null,tmr=null;
  const hide=()=>{clearTimeout(tmr);tip.classList.remove('show');if(cur&&cur.dataset.tip&&!cur.title)cur.title=cur.dataset.tip;cur=null;};
  document.addEventListener('mouseover',e=>{const el=e.target.closest&&e.target.closest('[title]');if(!el||el===cur)return;hide();
    const t=el.getAttribute('title');if(!t)return;cur=el;el.dataset.tip=t;el.removeAttribute('title');  /* stop the native box */
    tmr=setTimeout(()=>{if(!document.body.contains(tip))document.body.appendChild(tip);tip.textContent=t;const r=el.getBoundingClientRect();tip.classList.add('show');
      const w=tip.offsetWidth,h=tip.offsetHeight;let x=Math.min(window.innerWidth-w-8,Math.max(8,r.left+r.width/2-w/2)),y=r.bottom+8;if(y+h>window.innerHeight-8)y=r.top-h-8;
      tip.style.left=x+'px';tip.style.top=y+'px';},350);},true);
  document.addEventListener('mouseout',e=>{if(cur&&(!e.relatedTarget||!cur.contains(e.relatedTarget)))hide();},true);
  document.addEventListener('mousedown',hide,true);document.addEventListener('scroll',hide,true);})();
function courseTips(root){(root||document).querySelectorAll('button,.chip,.tag2,.tag,h3,.mm,.nb,option,.qbadge,.lbl').forEach(el=>{
  if(el.title||el.dataset.ct||el.dataset.tip)return;const t=el.textContent||'';if(t.length>80)return;const info=courseInfo(t);if(info){el.title=info;el.dataset.ct='1';}});}
new MutationObserver(ms=>{if(ms.every(x=>x.target.closest&&x.target.closest('[data-tt],[data-cd],#botpanel,#clock,#nowpill,#sync,#toasts')))return;  /* ignore the ticking clock */
  clearTimeout(STATE._ct);STATE._ct=setTimeout(()=>{courseTips(document.body);maskPrivate($('#main'));maskPrivate($('#drpop'));},60);}).observe(document.documentElement,{childList:true,subtree:true});
const ICONS={
 home:'<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
 timer:'<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6"/>',
 chart:'<path d="M5 20V11M11 20V5M17 20v-8M3 20h18"/>',
 cards:'<rect x="3" y="7" width="14" height="13" rx="2"/><path d="M7 3h12a2 2 0 0 1 2 2v11"/>',
 quiz:'<path d="M10 6h10M10 12h10M10 18h10"/><path d="M3.5 6l1.5 1.5L8 4.5M3.5 12l1.5 1.5L8 10.5M3.5 18l1.5 1.5L8 16.5"/>',
 labs:'<path d="M9 3h6M10 3v6L4.6 18.4A1.7 1.7 0 0 0 6.1 21h11.8a1.7 1.7 0 0 0 1.5-2.6L14 9V3"/><path d="M7.5 15h9"/>',
 target:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.2"/>',
 notes:'<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
 cal:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
 compass:'<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
 money:'<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2.6"/><path d="M6 10v4M18 10v4"/>',
 book:'<path d="M4 19V5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M8 7h7"/>',
 gear:'<circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v3M12 18.5v3M4.6 4.6l2.1 2.1M17.3 17.3l2.1 2.1M2.5 12h3M18.5 12h3M4.6 19.4l2.1-2.1M17.3 6.7l2.1-2.1"/>',
 check:'<path d="M5 12.5l4.2 4.2L19 7"/>',
 trend:'<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
 repeat:'<path d="M17 2l4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/>',
 ruler:'<path d="M3 17L17 3l4 4L7 21z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>',
 flame:'<path d="M12 22c4 0 7-3 7-7 0-4-3-6-4-10-2 2-3 4-3 6-1-1-2-2-2-4-2 2-5 5-5 8 0 4 3 7 7 7z"/>',
 image:'<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="8.5" cy="9.5" r="1.6"/><path d="M4 18l5.5-5.5 3.5 3.5 3-3 4.5 4.5"/>',
 mind:'<circle cx="12" cy="12" r="2.6"/><circle cx="4.5" cy="6" r="1.8"/><circle cx="19.5" cy="6" r="1.8"/><circle cx="4.5" cy="18" r="1.8"/><circle cx="19.5" cy="18" r="1.8"/><path d="M6 7l4 3.5M18 7l-4 3.5M6 17l4-3.5M18 17l-4-3.5"/>',
 sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'};
function ic(name,color,size){size=size||22;const g=Math.round(size*.64);
  return `<span class="sq" style="background:${color};width:${size}px;height:${size}px;border-radius:${Math.round(size*.26)}px"><svg viewBox="0 0 24 24" width="${g}" height="${g}" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]||''}</svg></span>`;}
const NAV=[['today','home','Today','#0a84ff',0],['focus','timer','Focus','#ff9f0a',0],['stats','chart','Statistics','#30d158',0],['cards','cards','Flashcards','#5e5ce6',1],['quiz','quiz','Quiz','#bf5af2',1],['labs','labs','Labs','#32ade6',1],['mistakes','target','Mistakes & doubts','#ff453a',1],['notes','notes','Notes','#ff9500',1],['mindmap','mind','Mind map','#ff2d55',1],['diagrams','image','Diagrams','#00c7be',1],['doc:03-Daily-Routine.md','cal','Routine','#ff375f',2],['doc:04-90-Day-Plan.md','compass','Plan','#64d2ff',2],['doc:05-Money-Plan.md','money','Money','#34c759',2],['doc:07-Study-Protocol.md','book','Study protocol','#ac8e68',2],['settings','gear','Settings','#8e8e93',3]];

async function api(p,body){
  const r=await fetch(p,body!==undefined?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
  if(r.status===401&&!p.includes('/password')){showAuth('login');throw new Error('signed out');}
  if(!r.ok)throw new Error(await r.text());
  return (r.headers.get('content-type')||'').includes('json')?r.json():r.text();
}
function toast(msg,kind){const t=document.createElement('div');t.className='toast '+(kind||'');t.textContent=msg;$('#toasts').appendChild(t);setTimeout(()=>t.classList.add('out'),2800);setTimeout(()=>t.remove(),3300);}
function confetti(){const cols=[getComputedStyle(document.documentElement).getPropertyValue('--acc'),getComputedStyle(document.documentElement).getPropertyValue('--acc2'),'#34d399','#fbbf24','#f472b6'];
  for(let i=0;i<90;i++){const c=document.createElement('div');c.className='confetti';c.style.left=Math.random()*100+'vw';c.style.background=cols[i%cols.length];c.style.animationDuration=(1.8+Math.random()*1.8)+'s';c.style.animationDelay=(Math.random()*.4)+'s';document.body.appendChild(c);setTimeout(()=>c.remove(),4200);}}
/* notify (Nov 23, his ask): popup in the app that stays until dismissed + Windows desktop notification that stays until clicked.
   opts: {title, icon, action:{label, fn}} */
function notify(msg,opts){opts=opts||{};const title=opts.title||'Dream Routine';
  toast('🔔 '+msg);showPopup(title,msg,opts);
  if(S&&S.notifications!==false&&STATE.nativeToasts){  /* 🔔 Windows toast from "Dream Routine" (not "localhost") */
    api('/api/notify',{title,body:msg,sticky:opts.sticky!==false,tag:'dr'+Date.now(),group:opts.phase?'phase':'dr',page:STATE.view||'today'}).catch(()=>{});if(opts.phase)STATE.phaseToasts=true;return;}
  if(S&&S.notifications!==false&&'Notification' in window&&Notification.permission==='granted'){
    try{const n=new Notification(title,{body:msg,requireInteraction:opts.sticky!==false,tag:'dr-'+title,renotify:true,silent:false});
      n.onclick=()=>{try{window.focus();}catch(e){}n.close();};if(opts.phase)(STATE.phaseNotes=STATE.phaseNotes||[]).push(n);}catch(e){}}}
/* a timer alert is only true until the timer moves on: starting/skipping closes the old popup + Windows notifications */
function clearPhaseAlerts(){(STATE.phaseNotes||[]).forEach(n=>{try{n.close();}catch(e){}});STATE.phaseNotes=[];
  if(STATE.nativeToasts&&STATE.phaseToasts){STATE.phaseToasts=false;api('/api/notify',{clear:'phase'}).catch(()=>{});}
  const box=$('#drpop');if(box&&box.dataset.kind==='phase')box.hidden=true;}
function showPopup(title,msg,opts){
  let box=$('#drpop');if(!box){box=document.createElement('div');box.id='drpop';document.body.appendChild(box);}
  box.innerHTML=`<div class="popcard glass"><div class="popicon">${opts.icon||'🔔'}</div><div class="poptitle">${esc(title)}</div><div class="popmsg">${esc(msg)}</div>
    <div class="popbtns">${opts.action?`<button id="popGo">${esc(opts.action.label)}</button>`:''}<button class="ghost" id="popOk">${opts.action?'Later':'OK'}</button></div></div>`;
  box.dataset.kind=opts.phase?'phase':'';box.hidden=false;const close=()=>{box.hidden=true;};
  $('#popOk').onclick=close;if(opts.action)$('#popGo').onclick=()=>{close();if(!opts.phase||actOK('go'))opts.action.fn();};
  try{window.focus();}catch(e){}}
function askNotifyPermission(){if('Notification' in window&&Notification.permission==='default'){try{Notification.requestPermission();}catch(e){}}}
function ring(p,color,size){size=size||64;const r=size/2-6,c=2*Math.PI*r;p=Math.max(0,Math.min(1,p||0));
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}"><circle cx="${size/2}" cy="${size/2}" r="${r}" class="ringbg"/><circle cx="${size/2}" cy="${size/2}" r="${r}" fill="none" stroke="${color}" stroke-width="6" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c*(1-p)}" transform="rotate(-90 ${size/2} ${size/2})" class="ringfg"/></svg>`;}
function links(el){el.querySelectorAll('a').forEach(a=>a.target='_blank');}
const fmt=m=>String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
const toMin=t=>{const [h,m]=t.split(':').map(Number);return h*60+m;};

/* ---------- theme ---------- */
function applyTheme(s){s=s||S;const th=s.theme==='system'?(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'):s.theme;
  const de=document.documentElement;de.dataset.theme=th;de.style.setProperty('--acc',s.accent);de.style.setProperty('--acc2',s.accent2);
  document.querySelectorAll('#themeseg button').forEach(b=>b.classList.toggle('on',b.dataset.t===s.theme));
  try{localStorage.setItem('dr_look',JSON.stringify({theme:s.theme,accent:s.accent,accent2:s.accent2}));}catch(e){}}
try{const l=JSON.parse(localStorage.getItem('dr_look')||'null');if(l)applyTheme(l);}catch(e){}
matchMedia('(prefers-color-scheme: light)').addEventListener('change',()=>{if(S)applyTheme();else{try{const l=JSON.parse(localStorage.getItem('dr_look')||'null');if(l)applyTheme(l);}catch(e){}}});

/* ---------- 🤖 in-app assistant: chat bubble that runs Claude Code on this PC (bot.py) ---------- */
/* answers can quote files and web pages, so their HTML is never trusted: only plain formatting tags survive */
const BOT_TAGS=new Set('P BR STRONG B EM I CODE PRE UL OL LI H1 H2 H3 H4 H5 H6 BLOCKQUOTE TABLE THEAD TBODY TR TH TD HR A DEL'.split(' '));
function safeMd(t){if(!window.marked)return '<pre>'+esc(t)+'</pre>';const d=new DOMParser().parseFromString(marked.parse(t||''),'text/html');
  const walk=n=>{[...n.children].forEach(e=>{walk(e);if(!BOT_TAGS.has(e.tagName)){e.replaceWith(document.createTextNode(e.textContent));return;}
    const h=e.tagName==='A'?e.getAttribute('href')||'':'';[...e.attributes].forEach(a=>e.removeAttribute(a.name));
    if(/^https?:\/\//i.test(h)){e.setAttribute('href',h);e.setAttribute('target','_blank');e.setAttribute('rel','noopener noreferrer');}});};walk(d.body);return d.body.innerHTML;}
const BOT={msgs:[],session:'',mode:'ask',open:false,job:null};
try{Object.assign(BOT,JSON.parse(sessionStorage.getItem('dr_bot')||'{}'));}catch(e){}
function botSave(){try{sessionStorage.setItem('dr_bot',JSON.stringify({msgs:BOT.msgs.slice(-30),session:BOT.session,mode:BOT.mode,open:BOT.open,job:BOT.job}));}catch(e){}}
/* the bubble stays where he drops it: position = share of the free space, so it also fits after a resize */
let BPOS=(()=>{try{const p=JSON.parse(localStorage.getItem('dr_botpos'));if(p&&p.x>=0&&p.x<=1&&p.y>=0&&p.y<=1)return p;}catch(e){}return{x:1,y:1};})();
const BSZ=54,BGAP=14;
function botPlace(){const b=$('#botbtn'),W=innerWidth,H=innerHeight;if(!b)return;
  const x=BGAP+BPOS.x*Math.max(0,W-BSZ-2*BGAP),y=BGAP+BPOS.y*Math.max(0,H-BSZ-2*BGAP);
  Object.assign(b.style,{left:x+'px',top:y+'px',right:'auto',bottom:'auto'});b.classList.toggle('open',!!BOT.open);
  const p=$('#botpanel');if(!p)return;  /* chat opens beside the bubble, on the side with more room */
  const w=Math.min(420,W-BSZ-3*BGAP),h=Math.min(600,H-2*BGAP),left=x+BSZ/2>W/2?x-w-BGAP:x+BSZ+BGAP;
  Object.assign(p.style,{width:w+'px',height:h+'px',left:Math.max(BGAP,Math.min(left,W-w-BGAP))+'px',top:Math.max(BGAP,Math.min(y+BSZ-h,H-h-BGAP))+'px',right:'auto',bottom:'auto'});}
function botDrag(b){let d=null;
  b.addEventListener('pointerdown',e=>{if(e.button)return;const r=b.getBoundingClientRect();b._moved=false;d={x:e.clientX,y:e.clientY,l:parseFloat(b.style.left)||r.left,t:parseFloat(b.style.top)||r.top};try{b.setPointerCapture(e.pointerId);}catch(_){}});
  b.addEventListener('pointermove',e=>{if(!d)return;const dx=e.clientX-d.x,dy=e.clientY-d.y;if(!b._moved&&Math.hypot(dx,dy)<6)return;
    b._moved=true;b.classList.add('drag');const f=(v,m)=>Math.max(0,Math.min(1,(v-BGAP)/Math.max(1,m-BSZ-2*BGAP)));BPOS={x:f(d.l+dx,innerWidth),y:f(d.t+dy,innerHeight)};botPlace();});
  const end=()=>{if(!d)return;d=null;b.classList.remove('drag');if(b._moved){try{localStorage.setItem('dr_botpos',JSON.stringify(BPOS));}catch(_){}setTimeout(()=>{b._moved=false;},50);}};  /* a drag is not a click */
  b.addEventListener('pointerup',end);b.addEventListener('pointercancel',end);b.addEventListener('lostpointercapture',end);}
addEventListener('resize',botPlace);
/* a tap anywhere else in the app closes the chat window; the conversation (and a running answer) stays */
document.addEventListener('pointerdown',e=>{if(!BOT.open||(e.target.closest&&e.target.closest('#botpanel,#botbtn,#toasts')))return;STATE.editing=STATE.editing&&document.activeElement!==$('#botin');BOT.open=false;botSave();botDraw();},true);
function botShow(){const on=!!(S&&(!S.app||S.app.bot!==false))&&!$('#app').hidden&&!$('#qclock');  /* hidden in a timed quiz: that score must be yours */
  let b=$('#botbtn');if(!b){if(!on)return;b=document.createElement('button');b.id='botbtn';b.textContent='🤖';b.title='Ask Claude: quick answers, or fix something in the app. Drag to move';b.onclick=()=>{if(b._moved){b._moved=false;return;}BOT.open=!BOT.open;botSave();botDraw();if(BOT.open&&$('#botin'))$('#botin').focus();};document.body.appendChild(b);botDrag(b);botPlace();
    if(BOT.job)botPoll();}
  b.hidden=!on;b.classList.toggle('busy',!!BOT.job);const p=$('#botpanel');if(p)p.hidden=!on||!BOT.open;else if(on&&BOT.open)botDraw();}
function botMsg(m){if(m.who==='me')return `<div class="bmsg me">${esc(m.text)}</div>`;
  return `<div class="bmsg ai">${m.steps&&m.steps.length?`<div class="bsteps">${esc(m.steps[m.steps.length-1])}${m.steps.length>1?` · ${m.steps.length} steps`:''}</div>`:''}${m.text?`<div class="btxt">${safeMd(m.text)}</div>`:m.live?'<div class="bwait">Thinking…</div>':''}
    ${m.error?`<div class="berr">⚠️ ${esc(m.error)}</div>`:''}${m.note?`<div class="bnote">${esc(m.note)}</div>`:''}
    ${m.changed&&m.changed.length?`<div class="bnote">✏️ Changed: ${m.changed.map(esc).join(', ')}</div>${m.undone?'<div class="bnote">↩️ Undone</div>':m.undo?'<button class="ghost bundo">↩️ Undo this fix</button>':''}`:''}</div>`;}
function botList(){const l=$('#botlist');if(!l)return;const stick=l.scrollHeight-l.scrollTop-l.clientHeight<60;
  l.innerHTML=BOT.msgs.length?BOT.msgs.map(botMsg).join(''):`<div class="bhello"><b>Ask me anything</b><div class="lbl">Quick answers from your notes, plans and the web. I know which page or question you're on.</div>
    ${['Explain this in simple words','What should I study next?','How much did I study this week?'].map(x=>`<button class="chip bsug">${x}</button>`).join('')}</div>`;
  l.querySelectorAll('.bsug').forEach(b=>b.onclick=()=>botSend(b.textContent));l.querySelectorAll('.bundo').forEach(b=>b.onclick=botUndo);maskPrivate(l);if(stick)l.scrollTop=l.scrollHeight;}
function botDraw(){let p=$('#botpanel');if(!p){p=document.createElement('div');p.id='botpanel';p.className='glass';document.body.appendChild(p);}
  p.hidden=!BOT.open;botPlace();if(!BOT.open)return;const old=$('#botin')?$('#botin').value:'';
  p.innerHTML=`<div class="bhead"><b>🤖 Assistant</b><div class="seg"><button data-bm="ask" class="${BOT.mode==='ask'?'on':''}" title="Read-only: answers, never changes a file">💬 Ask</button><button data-bm="fix" class="${BOT.mode==='fix'?'on':''}" title="Can edit the app's code, notes, flashcards and quizzes. Checked afterwards, with Undo">🛠️ Fix</button></div>
     <button class="icon" id="botnew" title="Start a new chat">🧹</button><button class="icon" id="botx" title="Close (the chat stays)">✕</button></div>
    <div id="botlist"></div><div class="bfoot"><textarea id="botin" rows="1" placeholder="${BOT.mode==='fix'?'Describe the bug or change…':'Ask a question…'}"></textarea><button id="botgo">${BOT.job?'■ Stop':'Send'}</button></div>`;
  const i=$('#botin');i.value=old;const fit=()=>{i.style.height='40px';i.style.height=Math.max(40,Math.min(130,i.scrollHeight+2))+'px';};i.oninput=fit;fit();  /* one line, grows while typing */
  i.onfocus=()=>{STATE.editing=true;};i.onblur=()=>{STATE.editing=false;};
  i.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();if(!BOT.job)botSend();}else if(e.key==='Escape'){BOT.open=false;botSave();botDraw();}};
  p.querySelectorAll('[data-bm]').forEach(b=>b.onclick=()=>{BOT.mode=b.dataset.bm;botSave();botDraw();});
  $('#botx').onclick=()=>{BOT.open=false;botSave();botDraw();};
  $('#botnew').onclick=()=>{if(BOT.job)return toast('Stop the current answer first','err');BOT.msgs=[];BOT.session='';botSave();botDraw();};
  $('#botgo').onclick=()=>BOT.job?api('/api/bot/stop',{}).catch(e=>toast(e.message,'err')):botSend();botList();const l=$('#botlist');l.scrollTop=l.scrollHeight;}
function botContext(){const c=STATE.reportCtx;return `Page: ${c?c.module:VIEW_NAMES[STATE.view]||STATE.view}.`+(c&&c.ref?` Item: ${c.ref}.`:'')+(c&&c.text?` On screen: "${c.text.slice(0,900)}"`:'');}
async function botSend(t){const i=$('#botin'),text=(typeof t==='string'?t:i.value).trim();if(!text||BOT.job)return;
  BOT.job='starting';BOT.msgs.push({who:'me',text},{who:'ai',text:'',live:true});if(i)i.value='';botSave();botDraw();botShow();
  try{const r=await api('/api/bot/send',{message:text,mode:BOT.mode,context:botContext(),session:BOT.session});BOT.job=r.id;botSave();botPoll();}
  catch(e){BOT.job=null;Object.assign(BOT.msgs[BOT.msgs.length-1],{live:false,error:e.message});botSave();botDraw();botShow();}}
async function botPoll(){const id=BOT.job,m=BOT.msgs[BOT.msgs.length-1];if(!id||!m||BOT.polling)return;BOT.polling=true;let miss=0;
  while(BOT.job===id){let r;try{r=await api('/api/bot/poll',{id});miss=0;}catch(e){if(/fetch|network/i.test(e.message)&&++miss<20){await new Promise(z=>setTimeout(z,1000));continue;}BOT.job=null;Object.assign(m,{live:false,error:e.message});break;}
    const was=m.text+(m.steps||[]).length;Object.assign(m,{text:r.text,steps:r.steps,error:r.error,note:r.note,changed:r.changed});if(r.session)BOT.session=r.session;
    if(r.done){m.live=false;if(r.stopped&&!r.error)m.note=(m.note?m.note+' ':'')+'⏹ Stopped.';if(r.changed.length){BOT.msgs.forEach(x=>{x.undo=false;});m.undo=r.can_undo;}BOT.job=null;if(!BOT.open)toast('🤖 Your answer is ready');break;}
    if(was!==m.text+(m.steps||[]).length){botSave();botList();}await new Promise(z=>setTimeout(z,500));}
  BOT.polling=false;botSave();botDraw();botShow();}
async function botUndo(){try{const r=await api('/api/bot/undo',{});BOT.msgs.forEach(x=>{if(x.undo){x.undo=false;x.undone=true;}});botSave();botList();toast('↩️ Put back: '+r.files.join(', '));}catch(e){toast(e.message,'err');}}

/* ---------- 🚩 report a problem on the current page / item (quiz question, flashcard, note, mind map, plan…) ---------- */
const VIEW_NAMES={today:'Today',focus:'Focus',stats:'Statistics',cards:'Flashcards',quiz:'Quiz',labs:'Labs',mistakes:'Mistakes',notes:'Notes',mindmap:'Mind map',diagrams:'Diagrams',settings:'Settings'};
async function openReport(){
  const ctx=STATE.reportCtx||{module:VIEW_NAMES[STATE.view]||STATE.view||'app',ref:'',text:''};
  let list=[];try{list=await api('/api/reports');}catch(e){}
  const open=list.filter(r=>!r.done),fixed=list.filter(r=>r.done).slice(0,5);
  let box=$('#drpop');if(!box){box=document.createElement('div');box.id='drpop';document.body.appendChild(box);}
  box.dataset.kind='';box.innerHTML=`<div class="popcard glass repcard"><div class="popicon">🚩</div><div class="poptitle">Report a problem</div>
    <div class="repwhere"><b>${esc(ctx.module)}</b>${ctx.ref?' · '+esc(ctx.ref):''}${ctx.text?`<div class="lbl small">“${esc(ctx.text.slice(0,160))}${ctx.text.length>160?'…':''}”</div>`:''}</div>
    <div class="repkinds">${['wrong answer','unclear','typo','missing','bug','idea','other'].map((k,j)=>`<label class="chipck"><input type="radio" name="rk" value="${k}" ${j===(ctx.module==='Quiz'||ctx.module==='Flashcards'?0:4)?'checked':''}><span>${{'wrong answer':'❌ Wrong answer',unclear:'🤔 Unclear',typo:'✏️ Typo',missing:'🕳️ Missing',bug:'🐞 Bug',idea:'💡 Idea',other:'💬 Other'}[k]}</span></label>`).join('')}</div>
    <textarea id="repc" rows="3" placeholder="What's wrong? e.g. option B is also correct because…, or the answer should be 10,000 not 1,000"></textarea>
    <div class="popbtns"><button class="ghost" id="repx">Cancel</button><button id="repgo">🚩 Send report</button></div>
    ${open.length||fixed.length?`<div class="replist"><div class="lbl small">${open.length} open · Claude fixes these in the next session</div>${open.slice(0,6).map(r=>`<div class="repitem">⏳ <b>${esc(r.module)}</b> ${esc(r.ref)} — ${esc(r.comment.slice(0,90))}</div>`).join('')}${fixed.map(r=>`<div class="repitem done">✅ <b>${esc(r.module)}</b> ${esc(r.ref)} — ${esc(r.comment.slice(0,90))}</div>`).join('')}</div>`:''}</div>`;
  box.hidden=false;STATE.editing=true;const close=()=>{box.hidden=true;STATE.editing=false;};
  $('#repx').onclick=close;setTimeout(()=>$('#repc').focus(),50);
  $('#repc').onkeydown=e=>e.stopPropagation();
  $('#repgo').onclick=async()=>{const kind=(box.querySelector('input[name="rk"]:checked')||{}).value||'other';
    try{await api('/api/report',{module:ctx.module,ref:ctx.ref,text:ctx.text,kind,comment:$('#repc').value});close();toast('🚩 Reported — Claude will check and fix it');}catch(e){toast(e.message,'err');}};}

/* ---------- ✅ agenda ticks + remarks (saved to data/agenda-checks.json; Claude reads them in the nudge) ---------- */
function wireAgenda(ag){
  document.querySelectorAll('.agrow[data-key]').forEach(el=>{const r=(ag.rows||[]).find(x=>x.key===el.dataset.key);if(!r)return;const n=+el.dataset.n,date=ag.date;
    const boxes=[...el.querySelectorAll('.agstep input')],t=el.querySelector('.agnote');
    const send=b=>api('/api/agenda/check',Object.assign({date,key:r.key,plan:r.plan,steps:n},b));
    const paint=()=>{const dn=boxes.filter(b=>b.checked).length;el.querySelectorAll('.agstep').forEach((li,i)=>li.classList.toggle('ticked',!!(boxes[i]&&boxes[i].checked)));
      const c=el.querySelector('.agcount');c.className='agcount '+(dn>=n?'ok':dn?'part':'');c.textContent=(dn>=n?'✅':dn?'🟡':'⬜')+' '+dn+'/'+n;
      el.classList.toggle('agdone',dn>=n);el.querySelector('.agall').textContent=dn>=n?'↩️ Untick all':'✅ Mark all done';};
    boxes.forEach((b,i)=>{b.checked=(r.done||[]).includes(i);b.onchange=async()=>{paint();try{await send({step:i,done:b.checked});if(boxes.every(x=>x.checked))toast('✅ Block done — nice work');}catch(e){toast(e.message,'err');}};});
    el.querySelector('.agall').onclick=async e=>{e.preventDefault();const to=!boxes.every(x=>x.checked);
      for(let i=0;i<boxes.length;i++)if(boxes[i].checked!==to){boxes[i].checked=to;try{await send({step:i,done:to});}catch(err){}}paint();if(to)toast('✅ Block done — nice work');};
    const save=async()=>{try{await send({remark:t.value});}catch(e){toast(e.message,'err');}};
    const grow=()=>{t.style.height='auto';t.style.height=Math.min(160,t.scrollHeight)+'px';};
    t.onfocus=()=>{STATE.editing=true;};t.oninput=()=>{grow();clearTimeout(t._s);t._s=setTimeout(save,800);};
    t.onblur=()=>{STATE.editing=false;clearTimeout(t._s);save();};grow();paint();});}

/* ---------- 🔄 restart / update ---------- */
function updateBanner(){if($('#updbar'))return;const d=document.createElement('div');d.id='updbar';d.className='updbar glass';
  d.innerHTML='<span>🆕 A new version of the app is ready</span><button id="updgo">🔄 Restart now</button><button class="ghost" id="updx">Later</button>';
  document.body.appendChild(d);$('#updgo').onclick=()=>restartApp();$('#updx').onclick=()=>d.remove();}
async function restartApp(){
  const o=document.createElement('div');o.className='restartov';o.innerHTML='<div class="glass card"><div class="spin">🔄</div><b>Restarting Dream Routine…</b><div class="lbl small">Loading the latest version — you stay signed in</div></div>';document.body.appendChild(o);
  try{tsave();}catch(e){}
  try{await api('/api/restart',{});}catch(e){o.remove();return toast('Restart failed: '+e.message,'err');}
  await new Promise(r=>setTimeout(r,1500));
  for(let i=0;i<60;i++){try{const r=await fetch('/api/sync',{cache:'no-store'});if(r.ok||r.status===401){const j=r.ok?await r.json():{};if(!j.update){location.reload();return;}}}catch(e){}await new Promise(r=>setTimeout(r,500));}
  o.remove();toast('The app did not come back — run "Start Dream App" once','err');}

/* ---------- auth ---------- */
const b64uBuf=s=>{s=s.replace(/-/g,'+').replace(/_/g,'/');s+='='.repeat((4-s.length%4)%4);return Uint8Array.from(atob(s),c=>c.charCodeAt(0)).buffer;};
const bufB64u=b=>btoa(String.fromCharCode(...new Uint8Array(b))).replace(/[+]/g,'-').replace(/[/]/g,'_').replace(/=+$/,'');
const fpReady=()=>!!(window.PublicKeyCredential&&location.hostname==='localhost');
async function fingerprintLogin(){
  const err=$('#aerr');if(err)err.textContent='';
  if(!fpReady())return void(err&&(err.textContent='Open the app at http://localhost:8788 to use the fingerprint.'));
  if(!window._fpSet)return void(err&&(err.textContent='👆 Not set up yet — sign in with your password once, then Settings → 👆 Fingerprint sign-in.'));
  try{const or=await fetch('/api/webauthn/login/options',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
    if(!or.ok){if(err)err.textContent=await or.text();return;}
    const o=await or.json();o.challenge=b64uBuf(o.challenge);o.allowCredentials=o.allowCredentials.map(c=>({...c,id:b64uBuf(c.id)}));
    const c=await navigator.credentials.get({publicKey:o});
    const r=await fetch('/api/webauthn/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:c.id,
      clientDataJSON:bufB64u(c.response.clientDataJSON),authenticatorData:bufB64u(c.response.authenticatorData),signature:bufB64u(c.response.signature)})});
    if(r.ok)return boot();
    if(err)err.textContent=await r.text();
  }catch(e){if(err)err.textContent=e.name==='NotAllowedError'?'Fingerprint cancelled — try again or use your password.':'Fingerprint: '+e.message;}
}
async function fingerprintSetup(pw){
  if(!fpReady())throw new Error('Open the app at http://localhost:8788 (not 127.0.0.1) to set up the fingerprint');
  const o=await api('/api/webauthn/register/options',{password:pw});
  o.challenge=b64uBuf(o.challenge);o.user.id=b64uBuf(o.user.id);o.excludeCredentials=o.excludeCredentials.map(c=>({...c,id:b64uBuf(c.id)}));
  let c;try{c=await navigator.credentials.create({publicKey:o});}
  catch(e){throw new Error(e.name==='NotAllowedError'?'Cancelled, or Windows Hello is not set up (Windows Settings → Accounts → Sign-in options → Fingerprint)':e.name==='InvalidStateError'?'This PC is already set up':e.message);}
  await api('/api/webauthn/register',{clientDataJSON:bufB64u(c.response.clientDataJSON),attestationObject:bufB64u(c.response.attestationObject),label:'Windows Hello · this PC'});
}
function showAuth(mode,fp){['#botbtn','#botpanel'].forEach(q=>{const e=$(q);if(e)e.hidden=true;});window._fpSet=!!fp;
  STATE.loops.forEach(clearInterval);STATE.loops=[];if(STATE.wk){STATE.wk.terminate();STATE.wk=null;}
  $('#app').hidden=true;const a=$('#auth');a.hidden=false;const setup=mode==='setup';
  let nm='';try{nm=localStorage.getItem('dr_name')||'';}catch(e){}
  const hr=new Date().getHours(),greet=hr<5?'Late night, still going':hr<12?'Good morning':hr<17?'Good afternoon':'Good evening';
  a.innerHTML=`<div class="lkclock"><div class="wordmark"><span class="wm-logo"><svg viewBox="0 0 24 24" width="24" height="24" fill="#fff"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg><i class="star" style="top:9px;right:10px"></i><i class="star" style="bottom:11px;right:8px;width:2px;height:2px"></i></span><span class="wm-text"><b>Dream</b> Routine</span></div><div class="lkdate" id="lkdate"></div><div class="lktime" id="lktime"></div>
   <div class="lkgreet">${greet}${nm?', '+esc(nm):''} · one focused block beats a perfect plan</div></div>
   <div class="lock">
   <div class="avatar">${nm?esc(nm[0].toUpperCase()):'<svg viewBox="0 0 24 24" width="46" height="46" fill="#fff"><circle cx="12" cy="8.5" r="4.2"/><path d="M3.8 21c.9-4.4 4.3-6.6 8.2-6.6s7.3 2.2 8.2 6.6z"/></svg>'}</div>
   <div class="lockname">${setup?'Create your account':(nm?esc(nm):'Dream Routine')}</div>
   <div class="lockhint">${setup?'First run — stored as a salted hash on this PC only.':'Enter your username and password'}</div>
   <form id="af" class="lockform">
    <input id="au" class="pillin" placeholder="Username" value="${setup?'admin':''}" autocomplete="username" required>
    <div class="pwrow"><input id="ap" class="pillin" type="password" placeholder="${setup?'New password (8+ characters)':'Password'}" autocomplete="${setup?'new-password':'current-password'}" required>
     ${setup?'':'<button type="submit" id="abtn" class="go" aria-label="Sign in" title="Sign in"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg></button>'}</div>
    ${setup?'<input id="ap2" class="pillin" type="password" placeholder="Confirm password" autocomplete="new-password" required><button type="submit" id="abtn" class="pillbtn">Create account</button>':''}
    ${setup?'':'<div class="enterhint">Press <kbd>Enter ↵</kbd> or tap the arrow to sign in</div>'}
    <div id="aerr" class="err"></div></form>
   ${!setup?'<button type="button" id="afp" class="fpbtn"><span class="fpic">👆</span> Sign in with fingerprint</button>':''}
   ${setup?'':'<div class="lockhint small">Forgot it? Delete <code>Dream App/config/auth.json</code> and reopen the app.</div>'}</div>`;
  $('#af').onsubmit=async e=>{e.preventDefault();if(window._authBusy)return;const u=$('#au').value.trim(),p=$('#ap').value;
    if(setup){if(p.length<8)return void($('#aerr').textContent='Use at least 8 characters.');if(p!==$('#ap2').value)return void($('#aerr').textContent='Passwords do not match.');}
    $('#abtn').disabled=true;window._authBusy=true;
    let r;try{r=await fetch(setup?'/api/setup':'/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user:u,password:p})});}
    finally{window._authBusy=false;if($('#abtn'))$('#abtn').disabled=false;}
    if(r.ok){const chk=await (await fetch('/api/session')).json();
      if(!chk.authed){$('#aerr').textContent='Password accepted, but the browser did not keep the session cookie. Tell Claude: "cookie blocked".';return;}
      return boot();}
    if(setup&&r.status===403){
      const lr=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user:u,password:p})});
      if(lr.ok)return boot();
      showAuth('login');$('#au').value=u;$('#aerr').textContent='An account already exists — sign in with its password.';$('#ap').focus();return;}
    $('#aerr').textContent=await r.text();$('#ap').value='';$('#ap').focus();
    const lf=$('#af');lf.classList.remove('shake');void lf.offsetWidth;lf.classList.add('shake');};
  if($('#afp'))$('#afp').onclick=fingerprintLogin;
  const tick=()=>{const d=new Date(),t=$('#lktime'),dt=$('#lkdate');if(!t)return;
    t.textContent=d.toLocaleTimeString([],{hour:'numeric',minute:'2-digit',hour12:true}).replace(/\s?[AP]M/i,'');
    dt.textContent=d.toLocaleDateString(undefined,{weekday:'long',day:'numeric',month:'long'});};
  tick();STATE.loops.push(setInterval(tick,1000));STATE.loops.push(setInterval(()=>fetch('/api/ping').catch(()=>{}),30000));
  setTimeout(()=>{const f=$(setup?'#ap':'#au');if(f)f.focus();},60);
}
async function boot(){
  const s=await (await fetch('/api/session')).json();
  if(s.look)applyTheme(s.look);
  if(s.setup_needed)return showAuth('setup');
  if(!s.authed)return showAuth('login',s.fingerprint);
  STATE.nativeToasts=!!s.native_toasts;
  $('#auth').hidden=true;$('#app').hidden=false;$('#who').textContent=s.user;$('#whoav').textContent=(s.user||'?')[0].toUpperCase();
  S=await api('/api/settings');applyTheme();try{localStorage.setItem('dr_name',S.name||'');}catch(e){}
  askNotifyPermission();
  STATE.blocks=(await api('/api/schedule')).blocks;
  try{STATE.tips=await api('/api/tips');}catch(e){STATE.tips=[];}
  if(!S.app||S.app.bubble_autostart!==false)launchBubble(true);  /* Settings → App & bubble → "Start the bubble with the app" */
  setTimeout(bubbleStatus,5000);
  if(!window._tipsShown){window._tipsShown=true;setTimeout(showTipsPopup,700);}
  document.querySelectorAll('#themeseg button').forEach(b=>b.onclick=async()=>{S.theme=b.dataset.t;applyTheme();S=await api('/api/settings',S);});
  setReveal(false);  /* privacy: hidden on every start; switch in Settings → 🔒 Privacy */
  $('#reportbtn').onclick=()=>openReport();
  $('#logout').onclick=async()=>{Object.assign(BOT,{msgs:[],session:'',job:null,open:false});try{sessionStorage.removeItem('dr_bot');}catch(e){}await api('/api/logout',{});showAuth('login');};
  nav();await go(STATE.view);startLoops();
  if(S.notifications&&'Notification' in window&&Notification.permission==='default')toast('Tip: Settings → enable desktop notifications for schedule alerts');
}

/* ---------- sync + schedule loop ---------- */
window.addEventListener('pagehide',()=>{try{navigator.sendBeacon('/api/bye',new Blob(['{}'],{type:'application/json'}));}catch(e){}});
function startLoops(){STATE.loops.forEach(clearInterval);STATE.loops=[setInterval(tick,(S.refresh_seconds||10)*1000)];
  /* 1-second clock from a Web Worker: keeps the timer, alerts and the desktop bubble live while the window is minimized */
  try{if(STATE.wk)STATE.wk.terminate();STATE.wk=new Worker(URL.createObjectURL(new Blob(['setInterval(()=>postMessage(0),500)'],{type:'text/javascript'})));STATE.wk.onmessage=()=>clock();}
  catch(e){STATE.loops.push(setInterval(clock,1000));}
  tick();clock();}
async function tick(){
  try{const r=await api('/api/sync');STATE.lastSync=Date.now();
    if(STATE.fp&&r.fp!==STATE.fp){
      const prevRefresh=S.refresh_seconds;S=await api('/api/settings');applyTheme();STATE.blocks=(await api('/api/schedule')).blocks;
      if(S.refresh_seconds!==prevRefresh){STATE.fp=r.fp;return startLoops();}
      toast('↻ Synced latest changes');if(!STATE.editing)go(STATE.view,true);}
    if(r.version){if(!STATE.ver)STATE.ver=r.version;else if(r.version!==STATE.ver&&!STATE.editing){location.reload();return;}}  /* another window restarted the app → this one reloads too */
    if(r.update&&!STATE.updShown){STATE.updShown=true;updateBanner();}
    STATE.fp=r.fp;$('#sync').innerHTML='<span class="dot ok"></span>Synced <span id="synclbl">just now</span>';
  }catch(e){if(e.message!=='signed out')$('#sync').innerHTML='<span class="dot bad"></span>Offline — retrying';}
  checkSchedule();bubbleStatus();
}
const DAYS=['sun','mon','tue','wed','thu','fri','sat'];
function dayMatch(spec,d){spec=(spec||'daily').toLowerCase();if(spec==='daily')return true;if(spec==='weekdays')return d>=1&&d<=5;if(spec==='weekends')return d===0||d===6;return spec.split(',').map(x=>x.trim()).includes(DAYS[d]);}
function short(l){l=l.replace(/\s+/g,' ').trim();const i=l.search(/[.(:]| — /);return (i>10?l.slice(0,i):l).slice(0,64).trim();}
function scheduleNow(){
  const now=new Date(),d=now.getDay(),mins=now.getHours()*60+now.getMinutes(),items=[];
  if(d>=1&&d<=5)STATE.blocks.forEach(b=>items.push({start:toMin(b.start),end:toMin(b.end),label:short(b.label),p:b.p,kind:'block'}));
  (S.reminders||[]).forEach(r=>{if(dayMatch(r.days,d))items.push({start:toMin(r.time),end:toMin(r.time)+1,label:r.label,kind:'reminder'});});
  items.sort((a,b)=>a.start-b.start);
  return {cur:items.find(i=>i.kind==='block'&&i.start<=mins&&mins<i.end),next:items.find(i=>i.start>mins),items,mins};
}
/* ⏳ live countdown: a milestone in its last 3 days (72 h) shows h m s and ticks every second */
const CD_MS=72*36e5,cdTarget=x=>new Date(x.date+'T'+(x.time||'00:00')+':00').getTime();
function cdText(ms){const s=Math.max(0,Math.ceil(ms/1000)),p=n=>String(n).padStart(2,'0');return `${Math.floor(s/3600)}h ${p(Math.floor(s/60)%60)}m ${p(s%60)}s`;}
function cdTick(){document.querySelectorAll('[data-cd]').forEach(e=>{const left=+e.dataset.cd-Date.now(),on=left>0&&left<=CD_MS;e.hidden=!on;if(on){const t=cdText(left);if(e.textContent!==t)e.textContent=t;}});}
function clock(){
  cdTick();botShow();
  const n=new Date();$('#clock').textContent=n.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
  if(!S)return;timerTick();const sc=scheduleNow();
  $('#nowpill').innerHTML=(sc.cur?`<b>Now</b> ${esc(sc.cur.label)}${sc.cur.p?' <span class="lbl">('+esc(sc.cur.p)+')</span>':''}`:'<b>Free time</b>')+(sc.next?`<span class="sep">·</span><b>Next</b> ${esc(sc.next.label)} at ${fmt(sc.next.start)}`:'');
  const sl=$('#synclbl');if(sl&&STATE.lastSync){const s=Math.round((Date.now()-STATE.lastSync)/1000);sl.textContent=s<2?'just now':s+'s ago';}
}
function checkSchedule(){if(STATE.leader===false)return;
  if(!S)return;const sc=scheduleNow(),key0=new Date().toDateString();
  sc.items.forEach(i=>{if(i.start===sc.mins){const k=key0+'|'+i.start+'|'+i.label;let shared='';try{shared=localStorage.getItem('dr_fired')||'';}catch(e){}
      if(!STATE.fired[k]&&shared!==k){STATE.fired[k]=1;try{localStorage.setItem('dr_fired',k);}catch(e){}  /* one alert even with two windows / after a reload */beep();notify((i.kind==='block'?'Starting now: ':'Reminder: ')+i.label,{title:i.kind==='block'?'Next on your schedule':'Reminder',icon:i.kind==='block'?'📅':'⏰'});}}});
}

/* ---------- navigation ---------- */
function nav(){const s=$('#navlist');s.innerHTML='';let g=0;NAV.forEach(([k,icon,label,col,grp],i)=>{
  if(grp!==g){g=grp;const sp=document.createElement('div');sp.className='navgap';s.appendChild(sp);}
  const a=document.createElement('div');a.className='nav'+(k===STATE.view?' on':'');a.title=i<9?'Alt+'+(i+1):'';a.innerHTML=ic(icon,col,22)+'<span>'+label+'</span>';a.onclick=()=>go(k);s.appendChild(a);});
  const cur=NAV.find(n=>n[0]===STATE.view);const pt=$('#ptitle');if(pt)pt.textContent=cur?cur[2]:'';}
function globalKeys(e){if(e.altKey&&/^[1-9]$/.test(e.key)){e.preventDefault();go(NAV[+e.key-1][0]);}}
async function go(k,silent){
  const m=$('#main');const top=m.scrollTop;if(!silent)STATE.reportCtx=null;
  if(!silent){STATE.view=k;uiSave();STATE.editing=false;document.onkeydown=globalKeys;nav();m.innerHTML='<div class="skeleton"></div>';}
  try{
    if(k==='today')await vToday(m);else if(k==='cards')await vCards(m);else if(k==='quiz')await vQuiz(m);
    else if(k==='labs')await vLabs(m);else if(k==='mistakes')await vMistakes(m);else if(k==='mindmap')await vMind(m);else if(k==='diagrams')await vDiagrams(m);
    else if(k==='focus')await vFocus(m);else if(k==='stats')await vStats(m);else if(k==='notes')await vNotes(m);else if(k==='settings')await vSettings(m);else if(k.startsWith('doc:'))await vDoc(m,k.slice(4));
    if(silent)m.scrollTop=top;
  }catch(e){if(e.message!=='signed out')m.innerHTML='<div class="glass card">Error: '+esc(e.message)+'</div>';}
}
/* ---------- emoji decorator (Nov 23, his ask: "more emoji all over") ----------
   Adds an emoji in front of every page title, card heading and doc heading, by keyword. Purely visual. */
const EMO=[['log today','📒'],['all sessions','🏆'],["today's sessions",'🎯'],['add a session','➕'],['by label','🏷️'],['when you focus','🕒'],['statistic','📊'],
 ['focus','⏱️'],['today','☀️'],['log','📒'],['flashcard','🃏'],['quiz','🧠'],['wrong','❌'],['missed','❌'],['findings','🔍'],['lab','🧪'],
 ['mistake','🚩'],['notes','📝'],['note','📝'],['routine','📅'],['schedule','🗓️'],['plan','🧭'],['money','💰'],['budget','💰'],['salary','💸'],['saving','🏦'],
 ['study protocol','📘'],['study','📚'],['settings','⚙️'],['appearance','🎨'],['profile','👤'],['security','🔒'],['milestone','🏁'],['countdown','⏳'],
 ['reminder','⏰'],['sync','🔄'],['target','🎯'],['goal','🎯'],['streak','🔥'],['week','📆'],['month','🗓️'],['quarter','🗓️'],['exam','🎓'],['cert','🎓'],
 ['inbox','📥'],['az-700','🌐'],['az-400','🚀'],['cka','☸️'],['kubernetes','☸️'],['network','🌐'],['dsa','💻'],['c++','💻'],['english','🗣️'],
 ['read','📖'],['gym','💪'],['workout','💪'],['health','❤️'],['sleep','😴'],['win','🏅'],['fix','🔧'],['review','🔎'],['score','📈'],['progress','📈'],
 ['priority','⭐'],['rule','📌'],['tip','💡'],['why','💡'],['risk','⚠️'],['warning','⚠️'],['done','✅'],['habit','🔁'],['backlog','🗃️'],['roadmap','🗺️'],['career','🧗'],
 ['emergency','🛟'],['invest','📈'],['scroll','📵'],['anime','🎌'],['break','☕'],['morning','🌅'],['evening','🌙'],['weekend','🎉'],['history','📜']];
const HASEMO=/^\s*(\p{Extended_Pictographic}|[‹›←-⇿⌀-⏿■-➿⬀-⯿＋−])/u;
function emoFor(t){t=(t||'').toLowerCase();for(const [k,e] of EMO)if(t.includes(k))return e;return '';}
function decorate(root){
  (root||document).querySelectorAll('h1.page,h2,h3,h4,#ptitle').forEach(h=>{
    if(h.dataset.emo===h.textContent)return;const txt=h.textContent;
    if(HASEMO.test(txt)){h.dataset.emo=txt;return;}
    const e=emoFor(txt)||(h.matches('h1.page,#ptitle')?'✨':h.closest('.doc')?'🔸':'🔹');
    if(e){const s=document.createElement('span');s.className='emo';s.textContent=e+' ';h.prepend(s);}
    h.dataset.emo=h.textContent;});
  (root||document).querySelectorAll('button').forEach(b=>{
    if(b.dataset.emo||b.children.length||!b.textContent.trim()||HASEMO.test(b.textContent)||b.closest('.seg,.stepctl,.palette'))return;
    const e=emoFor2(b.textContent);if(e)b.textContent=e+' '+b.textContent.trim();b.dataset.emo='1';});}
const BEMO=[['sign out','🚪'],['save','💾'],['open timer','⏱️'],['submit','📤'],['check','✔️'],['reset','🔄'],['flip','🔄'],['next','➡️'],['prev','⬅️'],['back','⬅️'],
 ['shuffle','🔀'],['edit','✏️'],['delete','🗑️'],['remove','🗑️'],['add','➕'],['new','➕'],['log','📒'],['retry','🔁'],['again','🔁'],['change password','🔑'],['enable','🔔'],['test','🧪'],['export','📤'],['import','📥'],['close','✖️'],['finish','🏁'],['start','▶️'],['done','✅']];
function emoFor2(t){t=(t||'').toLowerCase();for(const [k,e] of BEMO)if(t.includes(k))return e;return '';}
document.addEventListener('click',e=>{const g=e.target.closest('[data-go]');if(!g||e.target.closest('button,a,input,select,textarea,summary'))return;go(g.dataset.go);});
new MutationObserver(()=>{clearTimeout(window._emoT);window._emoT=setTimeout(()=>decorate(document.getElementById('app')),30);})
  .observe(document.documentElement,{childList:true,subtree:true});
/* ---------- tips (Nov 29, his ask): study rules + Atomic Habits + money, on sign-in / Focus / session end ---------- */
const pick=a=>a[Math.floor(Math.random()*a.length)];
const tipSuffix=re=>{const x=tipFrom(re).replace(/[*_`]/g,'');return x?'\n\n💡 '+x:'';};
function tipFrom(match){const t=STATE.tips||[];const sec=t.find(x=>match.test(x.name))||pick(t.length?t:[{tips:['']}]);return sec&&sec.tips.length?pick(sec.tips):'';}
function showTipsPopup(){const t=STATE.tips||[];if(!t.length)return;
  let box=$('#drpop');if(!box){box=document.createElement('div');box.id='drpop';document.body.appendChild(box);}
  const draw=()=>{box.innerHTML=`<div class="popcard glass tipcard"><div class="popicon">💡</div><div class="poptitle">Before you start</div>
    ${t.map(sec=>`<div class="tiprow"><div class="tiphead">${esc(sec.name)}</div><div class="tiptext">${mdi(pick(sec.tips))}</div></div>`).join('')}
    <div class="popbtns"><button class="ghost" id="tipMore">🔀 More</button><button id="tipGo">🚀 Let's go</button></div></div>`;
    $('#tipMore').onclick=draw;$('#tipGo').onclick=()=>{box.hidden=true;};};
  draw();box.hidden=false;}
/* ---------- rich reader (Nov 25, his ask): short, scannable, collapsible, emoji, PDF for full details ---------- */
STATE.open=STATE.open||{};
function printDoc(title,html){const f=document.createElement('iframe');f.style.cssText='position:fixed;right:0;bottom:0;width:0;height:0;border:0';document.body.appendChild(f);
  const d=f.contentDocument;d.open();d.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>body{font-family:"Segoe UI",Arial,sans-serif;font-size:12px;color:#111;margin:22px;line-height:1.45}table{border-collapse:collapse;width:100%;margin:8px 0;page-break-inside:auto}tr{page-break-inside:avoid}td,th{border:1px solid #bbb;padding:4px 6px;vertical-align:top;text-align:left}th{background:#eee}h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;border-bottom:1px solid #ccc;padding-bottom:3px;margin-top:18px}h3{font-size:13px}code{background:#f2f2f2;padding:0 3px;border-radius:3px}del{color:#888}.badge{font-weight:600}</style></head><body><h1>${esc(title)}</h1><div style="color:#666;margin-bottom:12px">Dream Routine · printed ${new Date().toLocaleString()}</div>${html}</body></html>`);d.close();
  setTimeout(()=>{try{f.contentWindow.focus();f.contentWindow.print();}catch(e){toast('Print failed: '+e.message,'err');}setTimeout(()=>f.remove(),3000);},350);}
function badgeCells(root){root.querySelectorAll('td').forEach(td=>{const t=td.textContent.trim().toLowerCase();
  if(/^closed\b/.test(t))td.insertAdjacentHTML('afterbegin','<span class="badge ok">✅ Closed</span> ');
  else if(/^open\b/.test(t)&&t.length<40)td.innerHTML='<span class="badge bad">🔴 Open</span>'+td.innerHTML.replace(/^\s*open\b/i,'');
  else if(/^(done|yes|✓)\b/.test(t))td.insertAdjacentHTML('afterbegin','✅ ');
  else if(/^(no|missed|✗)\b/.test(t))td.insertAdjacentHTML('afterbegin','❌ ');});}
function sectionize(html){const tmp=document.createElement('div');tmp.innerHTML=html;let title='';const secs=[];let cur={title:'',nodes:[]};
  [...tmp.childNodes].forEach(n=>{if(n.nodeType===1&&n.tagName==='H1'&&!title&&!secs.length&&!cur.nodes.length){title=n.textContent;return;}
    if(n.nodeType===1&&(n.tagName==='H2'||(n.tagName==='H1'))){if(cur.title||cur.nodes.some(x=>x.nodeType===1||x.textContent.trim()))secs.push(cur);cur={title:n.textContent,nodes:[]};}else cur.nodes.push(n);});
  secs.push(cur);return {title,secs:secs.filter(s=>s.title||s.nodes.some(x=>x.nodeType===1||x.textContent.trim()))};}
function richDoc(host,text,key,pdfTitle){
  const html=md(text),{title,secs}=sectionize(html),open=STATE.open[key]||(STATE.open[key]=new Set(['0']));
  const emo=t=>HASEMO.test(t)?'':(emoFor(t)||'📌')+' ';
  host.innerHTML=`${title?`<div class="doctitle">${esc(title)}</div>`:''}
   <div class="doctools">${secs.length>2?`<select class="tocsel"><option value="">📑 Jump to a section (${secs.filter(s=>s.title).length})…</option>${secs.map((s,i)=>s.title?`<option value="${i}">${emo(s.title)}${esc(s.title)}</option>`:'').join('')}</select>`:''}<input class="docsearch" placeholder="🔍 Search this page…"><button class="ghost" data-x="open">📂 Expand all</button><button class="ghost" data-x="close">📁 Collapse all</button><button class="ghost" data-x="pdf">📄 PDF</button></div>
   <div class="secs">${secs.map((s,i)=>{const w=document.createElement('div');s.nodes.forEach(n=>w.appendChild(n));const rows=w.querySelectorAll('tr').length,lis=w.querySelectorAll('li').length;
     const meta=rows?`${Math.max(0,rows-1)} rows`:lis?`${lis} points`:'';
     return s.title?`<details class="glass card sec" data-i="${i}" ${open.has(String(i))?'open':''}><summary><span class="sectitle">${emo(s.title)}${esc(s.title)}</span>${meta?`<span class="secmeta">${meta}</span>`:''}</summary><div class="doc">${w.innerHTML}</div></details>`
       :`<div class="glass card doc intro">${w.innerHTML}</div>`;}).join('')}</div>`;
  badgeCells(host);links(host);
  host.querySelectorAll('details.sec').forEach(d=>d.ontoggle=()=>{d.open?open.add(d.dataset.i):open.delete(d.dataset.i);});
  const tsel=host.querySelector('.tocsel');
  if(tsel)tsel.onchange=()=>{const d=host.querySelector(`details.sec[data-i="${tsel.value}"]`);if(d){host.querySelectorAll('details.sec').forEach(x=>{if(x!==d)x.open=false;});d.open=true;d.scrollIntoView({behavior:'smooth',block:'start'});}tsel.value='';};
  host.querySelector('[data-x="open"]').onclick=()=>host.querySelectorAll('details.sec').forEach(d=>d.open=true);
  host.querySelector('[data-x="close"]').onclick=()=>host.querySelectorAll('details.sec').forEach(d=>d.open=false);
  host.querySelector('[data-x="pdf"]').onclick=()=>printDoc(pdfTitle||title||key,html);
  const q=host.querySelector('.docsearch');q.onfocus=()=>{STATE.editing=true;};q.onblur=()=>{STATE.editing=false;};
  q.oninput=()=>{const v=q.value.trim().toLowerCase();host.querySelectorAll('.secs>*').forEach(el=>{const hit=!v||el.textContent.toLowerCase().includes(v);el.style.display=hit?'':'none';if(v&&hit&&el.tagName==='DETAILS')el.open=true;});};}
/* ---------- Mind map (Nov 30, his ask): any notes/*mindmap*.md file, shown as comparison cards ---------- */
async function vMind(m){
  const list=(await api('/api/notes')).filter(n=>/mind[ _-]?map/i.test(n));
  if(!list.length){m.innerHTML='<div class="view"><h1 class="page">Mind map</h1><div class="glass card lbl">Create a note whose file name contains "mindmap" (e.g. notes/my-mindmap.md) with one ## section per family of look-alike topics, each with a comparison table.</div></div>';return;}
  STATE.mind=list.includes(STATE.mind)?STATE.mind:list[0];
  m.innerHTML=`<div class="view"><h1 class="page">Mind map</h1><div class="sub">🧠 Compare look-alike topics: learn the shared base once, then only the differences.</div>${list.length>1?`<div class="row">${list.map(n=>`<button class="chip mm ${n===STATE.mind?'on':''}" data-p="${esc(n)}">🧠 ${esc(n.replace('notes/','').replace(/\.md$/,'').replace(/[-_ ]?mind[-_ ]?map/i,'').toUpperCase()||'MAP')}</button>`).join('')}</div>`:''}<div id="rd"></div></div>`;
  m.querySelectorAll('.mm').forEach(b=>b.onclick=()=>{STATE.mind=b.dataset.p;uiSave();vMind(m);});
  const t=await api('/api/file?path='+encodeURIComponent(STATE.mind));
  const tree=mindTree(t);
  if(tree){const mv=document.createElement('div');mv.className='glass card mapviz';
    mv.innerHTML=`<div class="row between" style="margin-top:0"><h3 style="margin:0">🗺️ Visual map <span class="lbl" style="font-weight:500">· tap a box to open its next level</span></h3><span><button class="ghost" data-mx="open">📂 Open all</button> <button class="ghost" data-mx="close">📁 Close all</button> <button class="ghost" data-z="-1">➖</button> <button class="ghost" data-z="0">🔄 Fit</button> <button class="ghost" data-z="1">➕</button></span></div><div class="mapscroll"></div>`;
    $('#rd').before(mv);
    const box=mv.querySelector('.mapscroll');let z=null;
    const all=(n,f)=>{f(n);n.k.forEach(c=>all(c,f));};
    const draw=()=>{box.innerHTML=mindSvg(tree);const svg=box.querySelector('svg'),W=+svg.getAttribute('width');
      if(z===null)z=Math.min(1,(box.clientWidth-10)/W);svg.style.width=(W*z)+'px';svg.style.height='auto';
      svg.querySelectorAll('[data-nid]').forEach(g=>g.onclick=()=>{let hit=null;all(tree,n=>{if(String(n.id)===g.dataset.nid)hit=n;});
        if(hit&&hit.k.length){hit.open=!hit.open;if(!hit.open)all(hit,n=>{n.open=false;});draw();}});};
    draw();
    mv.querySelectorAll('[data-z]').forEach(b=>b.onclick=()=>{const d=+b.dataset.z;const svg=box.querySelector('svg'),W=+svg.getAttribute('width');
      z=d?Math.max(.3,Math.min(2,z+d*.15)):Math.min(1,(box.clientWidth-10)/W);svg.style.width=(W*z)+'px';svg.style.height='auto';});
    mv.querySelector('[data-mx="open"]').onclick=()=>{all(tree,n=>{n.open=true;});z=null;draw();};
    mv.querySelector('[data-mx="close"]').onclick=()=>{all(tree,n=>{n.open=false;});tree.open=true;z=null;draw();};}
  richDoc($('#rd'),t,STATE.mind,'Mind map');}
/* ---------- 🖼️ Diagrams (Dec 22, his ask): notes/diagrams/<deck>/ pictures by topic; 🙈 recall mode hides captions ---------- */
async function vDiagrams(m){
  const decks=await api('/api/diagrams');
  if(!decks.length){m.innerHTML='<div class="view"><h1 class="page">Diagrams</h1><div class="glass card lbl">Put pictures (png, jpg, webp, svg) in <b>notes/diagrams/&lt;course&gt;/</b>, for example notes/diagrams/my-course/. Add an index.md there for topics and captions: <b>## Topic</b>, then <b>### Title | file.png | source</b>, then the caption.</div></div>';return;}
  const D=decks.find(d=>d.deck===STATE.dgdeck)||decks[0];STATE.dgdeck=D.deck;
  const topics=[...new Set(D.items.map(i=>i.topic))];if(!topics.includes(STATE.dgtopic))STATE.dgtopic='';
  const src=i=>'/diagram/'+encodeURIComponent(D.deck)+'/'+encodeURIComponent(i.file);
  const count=t=>D.items.filter(i=>i.topic===t).length;
  m.innerHTML=`<div class="view"><h1 class="page">Diagrams</h1><div class="sub">🖼️ Tap a picture to open it full size. 🙈 Recall mode hides the captions: explain the flow out loud first, then check.</div>
    ${decks.length>1?`<div class="row">${decks.map(d=>`<button class="chip ${d===D?'on':''}" data-dd="${esc(d.deck)}">🖼️ ${esc(d.deck.toUpperCase())} (${d.items.length})</button>`).join('')}</div>`:''}
    <div class="row"><button class="chip ${STATE.dgtopic?'':'on'}" data-dt="">All (${D.items.length})</button>${topics.map(t=>`<button class="chip ${t===STATE.dgtopic?'on':''}" data-dt="${esc(t)}">${esc(t)} (${count(t)})</button>`).join('')}</div>
    <div class="row"><input id="dgq" placeholder="🔎 Search: ruleset, proxy, hub…" style="flex:1;min-width:200px"><button class="ghost" id="dgr">${STATE.dgrecall?'👁 Show captions':'🙈 Recall mode'}</button></div><div id="dgl"></div></div>`;
  const draw=()=>{const q=$('#dgq').value.trim().toLowerCase();
    const list=D.items.filter(i=>(!STATE.dgtopic||i.topic===STATE.dgtopic)&&(!q||(i.title+' '+i.topic+' '+i.caption).toLowerCase().includes(q)));
    $('#dgl').innerHTML=topics.filter(t=>list.some(i=>i.topic===t)).map(t=>`<h3 class="dgh">${esc(t)}</h3><div class="dggrid">${list.filter(i=>i.topic===t).map(i=>`<button class="glass card dgc" data-di="${list.indexOf(i)}"><img loading="lazy" src="${src(i)}" alt="${esc(i.title)}"><b>${esc(i.title)}</b>${STATE.dgrecall?'':`<span class="lbl small">${esc(i.caption)}</span>`}</button>`).join('')}</div>`).join('')||'<div class="glass card lbl">No diagram matches.</div>';
    $('#dgl').querySelectorAll('[data-di]').forEach(b=>b.onclick=()=>openDiagram(list,+b.dataset.di,src));};
  draw();const q=$('#dgq');q.oninput=draw;q.onfocus=()=>{STATE.editing=true;};q.onblur=()=>{STATE.editing=false;};
  m.querySelectorAll('[data-dd]').forEach(b=>b.onclick=()=>{STATE.dgdeck=b.dataset.dd;STATE.dgtopic='';uiSave();vDiagrams(m);});
  m.querySelectorAll('[data-dt]').forEach(b=>b.onclick=()=>{STATE.dgtopic=b.dataset.dt;uiSave();vDiagrams(m);});
  $('#dgr').onclick=()=>{STATE.dgrecall=!STATE.dgrecall;vDiagrams(m);};}
function openDiagram(list,i,src){
  const o=document.createElement('div');o.className='dgbox';o.tabIndex=-1;document.body.appendChild(o);STATE.editing=true;const was=STATE.reportCtx;let big=false,show=!STATE.dgrecall;
  const close=()=>{o.remove();STATE.editing=false;STATE.reportCtx=was;document.removeEventListener('keydown',keys,true);};
  const move=n=>{i=(i+n+list.length)%list.length;big=false;show=!STATE.dgrecall;draw();};
  const keys=e=>{if($('#drpop')&&!$('#drpop').hidden)return;const f={Escape:close,ArrowRight:()=>move(1),ArrowLeft:()=>move(-1)}[e.key];if(f){e.preventDefault();e.stopPropagation();f();}};
  const draw=()=>{const d=list[i];STATE.reportCtx={module:'Diagrams',ref:d.file,text:d.title+': '+d.caption};
    o.innerHTML=`<div class="dgtop"><b>${esc(d.title)}</b><span>${i+1} / ${list.length}</span><button class="ghost" data-a="prev">‹ Prev</button><button class="ghost" data-a="next">Next ›</button><button class="ghost" data-a="zoom">${big?'🔄 Fit':'🔍 Zoom'}</button><button class="ghost" data-a="rep">🚩 Report</button><button data-a="x">✕ Close</button></div>
      <div class="dgimg ${big?'big':''}"><img src="${src(d)}" alt="${esc(d.title)}"></div><div class="dgcap">${show?esc(d.caption)+(d.source?` <span>· ${esc(d.source)}</span>`:''):'<button class="ghost" data-a="show">👁 Show the explanation</button>'}</div>`;
    const on={prev:()=>move(-1),next:()=>move(1),zoom:()=>{big=!big;draw();},rep:()=>{const c=STATE.reportCtx;close();STATE.reportCtx=c;openReport();},x:close,show:()=>{show=true;draw();}};
    o.querySelectorAll('[data-a]').forEach(b=>b.onclick=()=>on[b.dataset.a]());};
  o.onclick=e=>{if(e.target===o)close();};document.addEventListener('keydown',keys,true);draw();o.focus();}
/* parse the first "## …map…" section's nested "- " list into a tree */
function mindTree(md){
  const lines=md.split('\n');let i=lines.findIndex(l=>/^##\s/.test(l)&&/map/i.test(l));if(i<0)return null;
  let nid=0;const root={t:'Map',k:[],id:nid++,open:true},stack=[{lvl:-1,n:root}];
  for(i=i+1;i<lines.length&&!/^##\s/.test(lines[i]);i++){
    const mm=lines[i].match(/^(\s*)[-*]\s+(.*)$/);if(!mm)continue;
    const lvl=Math.floor(mm[1].replace(/\t/g,'  ').length/2),node={t:mm[2].replace(/\*\*|`/g,'').trim(),k:[],id:nid++,open:false};
    while(stack.length>1&&stack[stack.length-1].lvl>=lvl)stack.pop();
    stack[stack.length-1].n.k.push(node);stack.push({lvl,n:node});}
  if(!root.k.length)return null;
  const top=root.k.length===1?root.k[0]:root;top.open=true;return top;}
function wrapTxt(s,w){const out=[];let cur='';s.split(' ').forEach(word=>{if(cur&&(cur+' '+word).length>w){out.push(cur);cur=word;}else cur=cur?cur+' '+word:word;});if(cur)out.push(cur);return out;}
/* left-to-right tree like a classic mind map: coloured branches, curved links, yellow leaves */
function mindSvg(tree){
  const COLW=330,CH=7.9,PAD=12,GAP=12,LH=17,PAL=['#5b8def','#2ec4b6','#f4a259','#bc6ff1','#ef476f','#06d6a0','#e6b800','#64a8ff'];
  let y=10,maxX=0;const nodes=[],edges=[];
  /* only OPEN nodes show their children; a closed node with children shows "▸ N" and opens one level per click */
  const place=(n,depth,color)=>{
    const kids=n.open?n.k:[];
    const maxc=depth===0?24:n.k.length?30:36;
    n.lines=wrapTxt(n.t+(n.k.length&&!n.open?`  ▸ ${n.k.length}`:''),maxc);n.h=n.lines.length*LH+PAD;
    n.w=Math.max(...n.lines.map(l=>l.length))*CH+28;n.x=10+depth*COLW;n.depth=depth;n.color=color;
    if(!kids.length){n.y=y+n.h/2;y+=n.h+GAP;}
    else{kids.forEach((c,i)=>place(c,depth+1,depth===0?PAL[i%PAL.length]:color));n.y=Math.max(y-(y-kids[0].y),(kids[0].y+kids[kids.length-1].y)/2);}
    maxX=Math.max(maxX,n.x+n.w);nodes.push(n);kids.forEach(c=>edges.push([n,c]));};
  place(tree,0,'#7c6cff');
  const W=Math.ceil(maxX+20),H=Math.ceil(y+10);
  const ed=edges.map(([a,b])=>{const x1=a.x+a.w,y1=a.y,x2=b.x,y2=b.y,mx=(x1+x2)/2;
    return `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="${b.color}" stroke-width="2.2" opacity=".85"/>`;}).join('');
  const dots=nodes.filter(n=>n.k.length&&n.open).map(n=>`<circle cx="${n.x+n.w}" cy="${n.y}" r="5" fill="#fff" stroke="${n.depth===0?'#7c6cff':n.color}" stroke-width="2.5"/>`).join('');
  const nd=nodes.map(n=>{const leaf=!n.k.length,closed=n.k.length&&!n.open;
    const fill=n.depth===0?'#7c6cff':leaf?'#ffe7a3':n.color;const tc=leaf?'#3a2f00':'#ffffff';
    return `<g data-nid="${n.id}" style="cursor:${leaf?'default':'pointer'}"><title>${esc(n.t)}${closed?' — click to open':n.k.length?' — click to close':''}</title><rect x="${n.x}" y="${n.y-n.h/2}" width="${n.w}" height="${n.h}" rx="10" fill="${fill}" stroke="${leaf?n.color:closed?'#ffffff':'none'}" stroke-width="${closed?2:1.6}" ${closed?'stroke-dasharray="5 4"':''}/>`+
      n.lines.map((l,i)=>`<text x="${n.x+14}" y="${n.y-n.h/2+PAD/2+13+i*LH}" font-size="${n.depth===0?14.5:13}" font-weight="${n.depth<2||n.k.length?700:500}" fill="${tc}">${esc(l)}</text>`).join('')+'</g>';}).join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="font-family:inherit;display:block;user-select:none">${ed}${nd}${dots}</svg>`;}
async function vDoc(m,rel,title){const t=await api('/api/file?path='+encodeURIComponent(rel));
  m.innerHTML=`<div class="view">${title?'<h1 class="page">'+esc(title)+'</h1>':''}<div class="sub">📁 ${esc(rel)}</div><div id="rd"></div></div>`;
  richDoc($('#rd'),t,rel,title||rel.replace(/^.*\//,'').replace(/\.md$/,''));}

/* ---------- Mistakes as cards ---------- */
STATE.mf=STATE.mf||'open';
const mdTabs=()=>`<div class="seg mdtabs">${[['mistakes','❌ Mistakes'],['doubts','❓ Doubts']].map(([k,l])=>`<button data-mt="${k}" class="${(STATE.mtab||'mistakes')===k?'on':''}">${l}</button>`).join('')}</div>`;
function hookTabs(m){m.querySelectorAll('[data-mt]').forEach(b=>b.onclick=()=>{STATE.mtab=b.dataset.mt;uiSave();vMistakes(m);});}
/* ❓ doubts to revisit: answer hidden until you try to recall it; "✅ Got it" / "🔁 Still unsure"; add new ones (Claude answers ⏳ rows) */
async function vDoubts(m){
  const all=await api('/api/doubts');STATE.df=STATE.df||'revisit';
  const courses=[...new Set(all.map(d=>d.course))];if(!STATE.dc||(STATE.dc!=='all'&&!courses.includes(STATE.dc)))STATE.dc=courses.find(c=>/700/.test(c))||'all';
  const inC=all.filter(d=>STATE.dc==='all'||d.course===STATE.dc),n=k=>inC.filter(d=>k==='waiting'?!d.answered:d.status===k).length;
  const show=inC.filter(d=>STATE.df==='all'||(STATE.df==='waiting'?!d.answered:d.status===STATE.df)).reverse();
  const notes=[...new Set(all.map(d=>d.note))];
  m.innerHTML=`<div class="view"><h1 class="page">Mistakes &amp; doubts</h1><div class="sub">❓ Every doubt you asked, until you can explain it yourself. Try to answer before you peek. Newest first.</div>${mdTabs()}
   <div class="row qcourses">${['all',...courses].map(c=>`<button class="chip ${STATE.dc===c?'on':''}" data-dc="${esc(c)}">${c==='all'?'📚 All':'🎓 '+esc(c)}</button>`).join('')}</div>
   <div class="grid"><div class="glass card stat"><div class="bigemo">🟡</div><div><div class="lbl">To revisit</div><div class="strong xl">${n('revisit')}</div></div></div>
    <div class="glass card stat"><div class="bigemo">✅</div><div><div class="lbl">Solved (I can explain it)</div><div class="strong xl">${n('solved')}</div></div></div>
    <div class="glass card stat"><div class="bigemo">⏳</div><div><div class="lbl">Waiting for Claude's answer</div><div class="strong xl">${n('waiting')}</div></div></div></div>
   <div class="doctools"><div class="seg" style="width:420px">${[['revisit','🟡 To revisit'],['solved','✅ Solved'],['waiting','⏳ Waiting'],['all','📋 All']].map(([k,l])=>`<button data-df="${k}" class="${STATE.df===k?'on':''}">${l}</button>`).join('')}</div>
    <input class="docsearch" id="dsq" placeholder="🔍 Search doubts…"></div>
   <div class="glass card dadd"><b>➕ New doubt</b><select id="dnote">${(notes.length?notes:['notes/az-700.md']).map(x=>`<option ${/700/.test(x)?'selected':''}>${esc(x)}</option>`).join('')}</select><input id="dq" placeholder="What are you unsure about? Claude answers it in the next session (short answer + example)"><button id="dgo">Add</button></div>
   <div id="dlist">${show.map(d=>`<div class="glass card dcard ${d.status}" data-k="${d.key}"><div class="dq">❓ ${mdi(d.q)}</div>
     ${d.answered?`<details><summary>👁 Show the answer (try first!)</summary><div class="da">💡 ${mdi(d.a)}</div>${d.ex?`<div class="dex">🧪 ${mdi(d.ex)}</div>`:''}</details>`:'<div class="lbl">⏳ Waiting for Claude’s answer</div>'}
     <div class="row dact"><span class="tag2">${esc(d.course)}</span>${d.reviews?`<span class="lbl">reviewed ${d.reviews}× · ${esc(d.at||'')}</span>`:''}<span style="flex:1"></span>
     ${d.answered?`<button class="ghost" data-ds="revisit">🔁 Still unsure</button><button data-ds="solved">✅ Got it</button>`:''}</div></div>`).join('')||'<div class="lbl">Nothing here. 🎉</div>'}</div></div>`;
  hookTabs(m);
  m.querySelectorAll('[data-dc]').forEach(b=>b.onclick=()=>{STATE.dc=b.dataset.dc;uiSave();vDoubts(m);});
  m.querySelectorAll('[data-df]').forEach(b=>b.onclick=()=>{STATE.df=b.dataset.df;uiSave();vDoubts(m);});
  m.querySelectorAll('[data-ds]').forEach(b=>b.onclick=async()=>{const k=b.closest('.dcard').dataset.k;try{await api('/api/doubts',{key:k,status:b.dataset.ds});
    toast(b.dataset.ds==='solved'?'✅ Marked solved — nice':'🔁 Kept on your revisit list');vDoubts(m);}catch(e){toast(e.message,'err');}});
  const q=$('#dsq');q.onfocus=()=>{STATE.editing=true;};q.onblur=()=>{STATE.editing=false;};
  q.oninput=()=>{const v=q.value.toLowerCase();m.querySelectorAll('.dcard').forEach(e=>e.style.display=!v||e.textContent.toLowerCase().includes(v)?'':'none');};
  const dq=$('#dq');dq.onfocus=()=>{STATE.editing=true;};dq.onblur=()=>{STATE.editing=false;};dq.onkeydown=e=>{e.stopPropagation();if(e.key==='Enter')$('#dgo').click();};
  $('#dgo').onclick=async()=>{try{await api('/api/doubts',{note:$('#dnote').value,q:dq.value});toast('❓ Added — Claude answers it next session');STATE.df='waiting';vDoubts(m);}catch(e){toast(e.message,'err');}};
}
async function vMistakes(m){if(STATE.mtab==='doubts')return vDoubts(m);const rel='labs/MISTAKES.md',t=await api('/api/file?path='+encodeURIComponent(rel));
  const toks=window.marked?marked.lexer(t):[];let sec='',cards=[];
  toks.forEach(k=>{if(k.type==='heading'&&k.depth<=3)sec=k.text;
    if(k.type==='table'){const tx=x=>typeof x==='string'?x:(x&&x.text)||'';const H=k.header.map(h=>tx(h).toLowerCase());
      if(!H.some(h=>h.includes('status')))return;(k.rows||k.cells||[]).forEach(r=>{const c=r.map(tx);const g=n=>{const i=H.findIndex(h=>h.includes(n));return i<0?'':c[i];};
        const status=g('status');cards.push({sec,date:c[0],ctx:c[1]||'',gap:c[2]||'',rest:H.map((h,i)=>[tx(k.header[i]),c[i]]).slice(3).filter(([h])=>!/status/i.test(h)),status,closed:/^\s*\**\s*closed/i.test(status)});});}});
  const nOpen=cards.filter(c=>!c.closed).length,nClosed=cards.length-nOpen;
  const show=cards.filter(c=>STATE.mf==='all'||(STATE.mf==='open'?!c.closed:c.closed)).reverse();
  const short=s=>s.replace(/^.*?—\s*/,'');
  m.innerHTML=`<div class="view"><h1 class="page">Mistakes &amp; doubts</h1><div class="sub">🧠 Every gap you hit, until a later lab or quiz proves it fixed. Newest first.</div>${mdTabs()}
   <div class="grid"><div class="glass card stat"><div class="bigemo">🔴</div><div><div class="lbl">Open</div><div class="strong xl">${nOpen}</div></div></div>
    <div class="glass card stat"><div class="bigemo">✅</div><div><div class="lbl">Closed (proven fixed)</div><div class="strong xl">${nClosed}</div></div></div>
    <div class="glass card stat"><div class="bigemo">📈</div><div><div class="lbl">Fix rate</div><div class="strong xl">${cards.length?Math.round(100*nClosed/cards.length):0}%</div></div></div></div>
   <div class="doctools"><div class="seg" style="width:300px">${[['open','🔴 Open'],['closed','✅ Closed'],['all','📋 All']].map(([k,l])=>`<button data-mf="${k}" class="${STATE.mf===k?'on':''}">${l}</button>`).join('')}</div>
    <input class="docsearch" id="msq" placeholder="🔍 Search mistakes…"><button class="ghost" id="mfull">📖 Full file</button><button class="ghost" id="mpdf">📄 PDF</button></div>
   <div id="mlist">${show.map(c=>`<div class="glass card mcard ${c.closed?'closed':'open'}">
     <div class="mhead"><span class="mdate">📅 ${mdi(c.date)}</span><span class="tag2">${c.sec.includes('Workflow')||c.sec.startsWith('B')?'⚙️ Workflow':'🧩 Knowledge'}</span><span class="mctx">🧪 ${mdi(c.ctx)}</span>${c.closed?'<span class="badge ok">✅ Closed</span>':'<span class="badge bad">🔴 Open</span>'}</div>
     <div class="mgap">❗ ${mdi(c.gap)}</div>
     <details><summary>🔧 Fix &amp; re-test</summary>${c.rest.map(([h,v])=>`<div class="mfield"><b>${/fix/i.test(h)?'🔧':/test/i.test(h)?'🧪':'📌'} ${esc(h)}</b><div>${mdi(v)}</div></div>`).join('')}${c.status?`<div class="mfield"><b>🏁 Status</b><div>${mdi(c.status)}</div></div>`:''}</details></div>`).join('')||'<div class="glass card lbl">🎉 Nothing here.</div>'}</div>
   <div id="mdoc"></div></div>`;
  hookTabs(m);m.querySelectorAll('[data-mf]').forEach(b=>b.onclick=()=>{STATE.mf=b.dataset.mf;vMistakes(m);});
  const q=$('#msq');q.onfocus=()=>{STATE.editing=true;};q.onblur=()=>{STATE.editing=false;};
  q.oninput=()=>{const v=q.value.toLowerCase();m.querySelectorAll('.mcard').forEach(e=>e.style.display=!v||e.textContent.toLowerCase().includes(v)?'':'none');};
  $('#mfull').onclick=()=>{const d=$('#mdoc');if(d.innerHTML){d.innerHTML='';return;}richDoc(d,t,rel,'Mistakes');d.scrollIntoView({behavior:'smooth'});};
  $('#mpdf').onclick=()=>printDoc('Mistakes — hands-on gap tracker',md(t));}

/* ---------- focus engine (Engross-style timer + stopwatch) ---------- */
const pad=n=>String(n).padStart(2,'0');
const ld=d=>d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate());
const hhmm=d=>pad(d.getHours())+':'+pad(d.getMinutes());
const mmss=s=>{s=Math.max(0,Math.round(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return (h?h+':'+pad(m):pad(m))+':'+pad(x);};
const fmtMin=m=>{m=Math.round(m);return m>=60?Math.floor(m/60)+'h'+(m%60?' '+(m%60)+'m':''):m+'m';};
let T={phase:'idle',running:false,endAt:0,left:0,session:1,distractions:0,startClock:'',startDate:'',label:'',note:'',mode:'timer',swStart:0,swAcc:0};
try{Object.assign(T,JSON.parse(localStorage.getItem('dr_timer')||'{}'));}catch(e){}
function tsave(){try{localStorage.setItem('dr_timer',JSON.stringify(T));}catch(e){}}
/* 👑 with several app windows open, ONE window owns the timer: it ends phases, fires alerts and talks to the bubble.
   The others just mirror it (storage events). A closed/frozen owner is replaced after 2.5 s. */
const WIN_ID=Math.random().toString(36).slice(2);
function claimLeader(){try{const l=JSON.parse(localStorage.getItem('dr_leader')||'null'),now=Date.now();
  if(!l||l.id===WIN_ID||now-l.t>2500){localStorage.setItem('dr_leader',JSON.stringify({id:WIN_ID,t:now}));return true;}return false;}catch(e){return true;}}
window.addEventListener('pagehide',()=>{try{const l=JSON.parse(localStorage.getItem('dr_leader')||'null');if(l&&l.id===WIN_ID)localStorage.removeItem('dr_leader');}catch(e){}});
/* 🖱️ double-click guard: one timer action per 0.7 s, and no "skip" in the first 2.5 s of a phase (a slow click + second click used to skip a break) */
function actOK(a){const now=Date.now();if(now-(STATE.lastAct||0)<700)return false;
  if(a==='skip'&&now-(T.phaseAt||0)<2500){toast('⏭ This just started — tap Skip again in a moment if you really mean it');return false;}
  STATE.lastAct=now;return true;}
/* two app windows open? keep them on the same timer (the other window's old copy used to fire stale alerts) */
window.addEventListener('storage',e=>{if(e.key!=='dr_timer'||!e.newValue)return;try{const was=T.phase+T.running+T.waiting;Object.assign(T,JSON.parse(e.newValue));
  if(was!==T.phase+T.running+T.waiting)clearPhaseAlerts();refreshFocusViews();updFloat(true);}catch(err){}});
const C=()=>S.timer;
const remaining=()=>T.running?Math.max(0,(T.endAt-Date.now())/1000):T.left;
const swElapsed=()=>T.swAcc+(T.running&&T.mode==='stopwatch'?(Date.now()-T.swStart)/1000:0);
const swActive=()=>T.mode==='stopwatch'&&(T.running||T.swAcc>0);
const timerActive=()=>T.mode==='timer'&&T.phase!=='idle';
const phaseLen=()=>(T.phase==='break'?C().break:T.phase==='long'?C().long_break:T.phase==='rev'?(C().revision||5):C().work+(T.ext||0))*60;
const phaseName=()=>T.phase==='work'?`Session ${T.session} of ${C().sessions}`:T.phase==='rev'?'📝 Revision':T.phase==='long'?'Long break':'Short break';
/* extend the running/paused work session (Dec 1, his ask) */
function extendTimer(min){if(T.mode!=='timer'||T.phase!=='work'||T.waiting)return;T.ext=(T.ext||0)+min;T.left+=min*60;if(T.running)T.endAt+=min*60000;T.warned=[];tsave();toast(`⏱️ +${min} min added to this session`);refreshFocusViews();updFloat(true);}
const displayTime=()=>T.mode==='stopwatch'?mmss(swElapsed()):mmss(T.phase==='idle'?C().work*60:remaining());
const todayTarget=()=>{const d=new Date().getDay();return d===6?S.targets.sat:d===0?S.targets.sun:S.targets.weekday;};
let _saveT=null,_phaseBusy=false;
function beep(){if(!S||!S.timer.sound)return;try{const a=new (window.AudioContext||window.webkitAudioContext)();[0,.28,.56].forEach(t=>{const o=a.createOscillator(),g=a.createGain();o.type='sine';o.frequency.value=880;o.connect(g);g.connect(a.destination);const s=a.currentTime+t;g.gain.setValueAtTime(.0001,s);g.gain.exponentialRampToValueAtTime(.25,s+.02);g.gain.exponentialRampToValueAtTime(.0001,s+.22);o.start(s);o.stop(s+.24);});}catch(e){}}
/* ⏰ countdown alerts (his ask, Dec 7): focus → 10, 5 and 1 min left; break → 1 min left. Each = ~2 s chime + popup + Windows notification + bubble wiggle */
function timeAlerts(){
  const l5=T.mode==='timer'&&T.phase==='work'&&T.running&&remaining()<=300;if(l5!==STATE.l5){STATE.l5=l5;if(STATE.view==='focus'&&!STATE.editing)refreshFocusViews();}
  if(T.mode!=='timer'||!T.running||T.waiting||!timerActive())return;
  const ap=S.app||{},rem=remaining(),marks=T.phase==='work'?(ap.alerts_focus||[10,5,1]):(ap.alert_break===false?[]:[1]);T.warned=T.warned||[];
  for(const mk of marks){
    if(rem<=mk*60&&rem>mk*60-30&&phaseLen()>mk*60+30&&!T.warned.includes(mk)){
      T.warned.push(mk);T.alertAt=Date.now();tsave();alarm5();
      if(T.phase==='work')notify(`${T.label?T.label+' · ':''}${mk===1?'Last minute — finish your sentence.':mk===5?'Wrap up this session, or add a few more minutes.':'10 minutes to go — stay with it.'}`,
        {title:`⏳ ${mk} minute${mk>1?'s':''} left`,icon:'⏳',phase:true,sticky:false,action:{label:'➕ +5 min',fn:()=>extendTimer(5)}});
      else notify(`Break ends in 1 minute — get back to your desk.`,{title:'☕ 1 minute of break left',icon:'☕',phase:true,sticky:false});
      refreshFocusViews();updFloat(true);break;}}}
/* 🎧 focus sounds (his ask, Dec 16): white / pink / brown noise, rain, ocean, fan, stream — generated live with Web Audio */
/* 🎧 focus sounds v2 (his ask, Dec 16): your own recordings (Dream App/sounds: rain + birds, river, crickets, lofi…),
   YouTube streams you add (lofi radio, 10-hour rain…), plus plain white / brown noise. Plays while focusing, pauses on breaks. */
const SND={ctx:null,nodes:[],kind:'off',aud:null};
const YT_DEFAULT=[{id:'jfKfPfyJRdk',name:'Lofi radio (Lofi Girl)'}];
const stations=()=>STATE.stations||(STATE.stations=YT_DEFAULT.slice());
function soundList(){const files=(STATE.soundFiles||[]).map(f=>['file:'+f,'🎵 '+f.replace(/\.[^.]+$/,'').replace(/[-_]+/g,' ')]);
  return [['off','🔇 Off'],...files,...stations().map(st=>['yt:'+st.id,'📺 '+st.name]),['brown','🟤 Brown noise'],['white','⚪ White noise']];}
function noiseBuffer(ctx,type){const n=ctx.sampleRate*4,b=ctx.createBuffer(2,n,ctx.sampleRate);
  for(let ch=0;ch<2;ch++){const d=b.getChannelData(ch);let last=0;for(let i=0;i<n;i++){const w=Math.random()*2-1;if(type==='white')d[i]=w*0.25;else{last=(last+.02*w)/1.02;d[i]=last*3.2;}}}return b;}
function ytCmd(func,args){const f=$('#ytframe');if(f&&f.contentWindow)f.contentWindow.postMessage(JSON.stringify({event:'command',func,args:args||[]}),'*');}
function stopNoise(){SND.nodes.forEach(n=>{try{n.stop&&n.stop();}catch(e){}try{n.disconnect();}catch(e){}});SND.nodes=[];
  if(SND.aud){SND.aud.pause();}if(SND.kind.startsWith('yt:'))ytCmd('pauseVideo');SND.kind='off';}
function playNoise(kind,vol){
  if(kind==='off'){stopNoise();return;}
  if(SND.kind===kind){if(SND.gain)SND.gain.gain.value=vol;if(SND.aud)SND.aud.volume=Math.min(1,vol);if(kind.startsWith('yt:'))ytCmd('setVolume',[Math.round(vol*100)]);return;}
  stopNoise();
  if(kind.startsWith('file:')){SND.aud=SND.aud||new Audio();const src='/sounds/'+encodeURIComponent(kind.slice(5));if(!SND.aud.src.endsWith(src))SND.aud.src=src;
    SND.aud.loop=true;SND.aud.volume=Math.min(1,vol);SND.aud.play().catch(()=>toast('🎧 Click any button in the app once, then the sound can start','err'));SND.kind=kind;return;}
  if(kind.startsWith('yt:')){const id=kind.slice(3);let box=$('#ytbox');
    if(!box){box=document.createElement('div');box.id='ytbox';box.className='glass';document.body.appendChild(box);}
    if(box.dataset.id!==id){box.dataset.id=id;box.innerHTML=`<div class="ythead"><span>📺 ${esc((stations().find(x=>x.id===id)||{}).name||'YouTube')}</span><button class="icon" id="ytmin" title="Show / hide the player">▾</button></div>
      <iframe id="ytframe" src="https://www.youtube.com/embed/${encodeURIComponent(id)}?autoplay=1&loop=1&playlist=${encodeURIComponent(id)}&enablejsapi=1&controls=1&rel=0" allow="autoplay; encrypted-media" title="Focus sound"></iframe>`;
      $('#ytmin').onclick=()=>box.classList.toggle('min');
      setTimeout(()=>ytCmd('setVolume',[Math.round(vol*100)]),2500);}
    else ytCmd('playVideo');box.hidden=false;SND.kind=kind;return;}
  try{SND.ctx=SND.ctx||new (window.AudioContext||window.webkitAudioContext)();SND.ctx.resume&&SND.ctx.resume();}catch(e){return;}
  const c=SND.ctx,g=c.createGain();g.gain.value=vol*0.8;g.connect(c.destination);SND.gain=g;
  const s=c.createBufferSource();s.buffer=noiseBuffer(c,kind);s.loop=true;s.start();SND.nodes.push(s);
  if(kind==='brown'){const lp=c.createBiquadFilter();lp.type='lowpass';lp.frequency.value=900;s.connect(lp);lp.connect(g);SND.nodes.push(lp);}else s.connect(g);
  SND.kind=kind;}
/* plays while a focus session runs (or always / during a 15-s preview); pauses on breaks, pause and waiting */
function noiseTick(){const n=STATE.noise||{kind:'off',vol:.35,always:false};
  const on=n.kind!=='off'&&(n.always||Date.now()<(STATE.previewUntil||0)||(T.mode==='timer'?T.phase==='work'&&T.running&&!T.waiting:T.running));
  if(on)playNoise(n.kind,n.vol);else if(SND.kind!=='off')stopNoise();}
function ytId(u){u=String(u||'').trim();const m=u.match(/(?:v=|youtu\.be\/|embed\/|live\/|shorts\/)([A-Za-z0-9_-]{11})/)||u.match(/^([A-Za-z0-9_-]{11})$/);return m?m[1]:'';}
/* ⏳ alarm: ~2 seconds of rising double chimes (respects the timer sound setting) */
function alarm5(){if(!S||!S.timer.sound||(S.app&&S.app.alert_sound===false))return;try{const a=new (window.AudioContext||window.webkitAudioContext)();
  for(let i=0;i<6;i++){const o=a.createOscillator(),g=a.createGain();o.type='triangle';o.frequency.value=i%2?1046:784;o.connect(g);g.connect(a.destination);
    const s=a.currentTime+i*0.33;g.gain.setValueAtTime(.0001,s);g.gain.exponentialRampToValueAtTime(.3,s+.03);g.gain.exponentialRampToValueAtTime(.0001,s+.3);o.start(s);o.stop(s+.32);}}catch(e){}}
/* 💥 "Hit me when distracted": a different quote every time (from tips.md "When distracted", else the built-in list) */
const DISTRACT_QUOTES=["If you don't sacrifice for what you want, what you want becomes the sacrifice.",
  "Discipline is choosing what you want most over what you want right now.","The phone will still be there after this session. The exam date won't move.",
  "You noticed the distraction — that's one rep. Now the next line.","Every distraction you resist is a vote for the person you're becoming.",
  "Effort now, pride later — or comfort now, regret later. Pick one.","You don't have to feel like it. Just do the next 5 minutes.",
  "The best time to refocus was 5 seconds ago. The next best time is now.","Small, boring, daily — that's how big things get built.",
  "Future you is watching this exact minute.","One more focused minute beats one more scroll.","Dreams don't work unless you do."];
function nextQuote(){const sec=(STATE.tips||[]).find(x=>/distract/i.test(x.name));const list=sec&&sec.tips.length?sec.tips:DISTRACT_QUOTES;
  let i=0;try{i=(+localStorage.getItem('dr_qi')||0)%list.length;localStorage.setItem('dr_qi',String(i+1));}catch(e){}return list[i];}
function distracted(){T.distractions=(T.distractions||0)+1;tsave();const d=$('#dcount');if(d)d.textContent=T.distractions;const q=nextQuote();
  let c=$('#qcard');if(!c){c=document.createElement('div');c.id='qcard';document.body.appendChild(c);}
  c.innerHTML=`<div class="qicon">💥</div><div class="qtext">${mdi(q)}</div><div class="qmeta">Distraction #${T.distractions} this session · back to it 💪</div>`;
  c.classList.remove('show');void c.offsetWidth;c.classList.add('show');clearTimeout(STATE.qT);STATE.qT=setTimeout(()=>c.classList.remove('show'),6000);
  if(document.hidden){if(STATE.nativeToasts)api('/api/notify',{title:'💥 Back to it',body:q,page:'focus'}).catch(()=>{});
    else if('Notification' in window&&Notification.permission==='granted'){try{new Notification('💥 Back to it',{body:q,tag:'dr-quote'});}catch(e){}}}}
async function recordSession(minutes,mode){STATE.todayAt=0;
  minutes=Math.round(minutes);if(minutes<1)return;
  try{await api('/api/sessions',{action:'add',date:T.startDate||ld(new Date()),start:T.startClock||hhmm(new Date()),minutes,label:T.label||'',distractions:T.distractions||0,note:T.note||'',mode});}
  catch(e){toast('Could not save session: '+e.message,'err');}
}
/* hold=true (Nov 22, his rule): the next phase is queued but WAITS for his click — breaks and sessions never auto-start */
function beginWork(hold){if(!hold)clearPhaseAlerts();T.phaseAt=Date.now();const n=new Date();T.mode='timer';T.phase='work';T.distractions=0;T.ext=0;T.warned=[];T.startClock=hhmm(n);T.startDate=ld(n);T.left=C().work*60;T.endAt=Date.now()+T.left*1000;T.running=!hold;T.waiting=!!hold;tsave();}
function beginBreak(long,hold){T.warned=[];T.phaseAt=Date.now();const len=(long?C().long_break:C().break)*60;if(len<=0){T.session++;beginWork(hold);return;}T.phase=long?'long':'break';T.left=len;T.endAt=Date.now()+len*1000;T.running=!hold;T.waiting=!!hold;tsave();}
function startWaiting(){clearPhaseAlerts();T.phaseAt=Date.now();if(T.phase==='rev')T.revStart=hhmm(new Date());if(T.phase==='work'){const n=new Date();T.startClock=hhmm(n);T.startDate=ld(n);T.distractions=0;}T.waiting=false;T.endAt=Date.now()+T.left*1000;T.running=true;tsave();}
const waitLabel=()=>T.phase==='work'?`▶ Start session ${T.session}`:T.phase==='rev'?'▶ Start revision':T.phase==='long'?'▶ Start long break':'▶ Start break';
function resetTimer(keepMode){const mode=T.mode;Object.assign(T,{phase:'idle',running:false,waiting:false,endAt:0,left:0,session:1,distractions:0,swStart:0,swAcc:0,startClock:'',startDate:''});if(keepMode)T.mode=mode;tsave();document.title='Dream Routine';}
async function phaseDone(){
  if(_phaseBusy)return;_phaseBusy=true;
  try{try{Object.assign(T,JSON.parse(localStorage.getItem('dr_timer')||'{}'));}catch(e){}
    if(!(timerActive()&&T.running&&!T.waiting&&Date.now()>=T.endAt))return;  /* already moved on (other window / bubble) */
    await completePhase(false);
  }finally{_phaseBusy=false;}
  refreshFocusViews();
}
/* ⏭ finish a focus session early (work's done) or skip a revision — same path as the timer running out */
async function finishEarly(){
  if(_phaseBusy||T.mode!=='timer'||T.waiting||!(T.phase==='work'||T.phase==='rev'))return;_phaseBusy=true;
  try{await completePhase(true);}finally{_phaseBusy=false;}refreshFocusViews();}
async function completePhase(early){
  clearPhaseAlerts();const c=C();
  const spent=Math.max(0,phaseLen()-Math.max(0,remaining()))/60;
  if(T.phase==='work'){
    await recordSession(spent,'timer');T.ext=0;beep();
    if((c.revision||0)>0){T.phase='rev';T.left=c.revision*60;T.endAt=Date.now()+T.left*1000;T.running=false;T.waiting=true;tsave();
      notify(`Session ${T.session} ${early?'finished early':'done'} (${Math.round(spent)} min). Revision: ${c.revision} min — say or write what you just learned, without looking.`,
        {title:'📝 Revision',icon:'📝',phase:true,action:{label:'▶ Start revision',fn:()=>{startWaiting();refreshFocusViews();}}});return;}
    return afterWork(c,`Session ${T.session} ${early?'finished early':'done'}.`);}
  if(T.phase==='rev'){
    if(spent>=1){const keep={start:T.startClock,note:T.note};T.startClock=T.revStart||hhmm(new Date());T.note='📝 revision';
      await recordSession(spent,'timer');T.startClock=keep.start;T.note=keep.note;}
    beep();return afterWork(c,early?'Revision skipped.':'Revision done.');}
  beep();T.session++;beginWork(true);
  notify(`Session ${T.session} of ${c.sessions} is ready when you are.`+tipSuffix(/study/i),{title:'Break over',icon:'⏰',phase:true,action:{label:`▶ Start session ${T.session}`,fn:()=>{startWaiting();refreshFocusViews();}}});
}
function afterWork(c,lead){
  const go=()=>{startWaiting();refreshFocusViews();};
  if(T.session>=c.sessions){notify(`${lead} All ${c.sessions} sessions done 🎉`,{title:'All sessions done',icon:'🏆'});confetti();resetTimer(true);return;}
  const long=T.session%c.long_every===0;beginBreak(long,true);
  notify(`${lead} `+(long?`Long break (${c.long_break} min) is ready.`:`${c.break} min break is ready.`)+tipSuffix(/habit|money/i),
    {title:'Session over',icon:'✅',phase:true,action:{label:long?'▶ Start long break':'▶ Start break',fn:go}});}
function timerTick(){
  STATE.leader=claimLeader();
  if(STATE.leader&&timerActive()&&T.running&&Date.now()>=T.endAt)phaseDone();
  const t=displayTime(),act=timerActive()||swActive();
  document.title=act?`${t} · ${T.phase==='break'||T.phase==='long'?'Break':T.phase==='rev'?'Revision':'Focus'} · Dream Routine`:'Dream Routine';
  document.querySelectorAll('[data-tt]').forEach(e=>{e.textContent=t;});
  const rg=$('#bigring');
  if(rg){let p=0;if(timerActive())p=1-remaining()/phaseLen();else if(swActive())p=(swElapsed()%3600)/3600;rg.setAttribute('stroke-dashoffset',String(+rg.dataset.c*(1-p)));}
  if(STATE.leader)timeAlerts();
  if(STATE.leader!==false)noiseTick();else if(SND.kind!=='off')stopNoise();
  updFloat();updPip();if(STATE.leader)pushTimerState();
}
/* ---------- 🫧 desktop bubble link (Dec 5): push state each second, run its commands ---------- */
function timerAction(a){const sw=T.mode==='stopwatch';
  if(['start','go','pause','resume','skip','ext1','ext2','ext5','ext10'].includes(a)&&!actOK(a))return;
  if(a==='start'){if(timerActive()||swActive())return;T.mode='timer';T.session=1;beginWork();}
  else if(a==='go'){if(T.waiting)startWaiting();else return;}
  else if(a==='pause'){if(!T.running)return;if(sw)T.swAcc=swElapsed();else T.left=remaining();T.running=false;tsave();}
  else if(a==='resume'){if(T.running||T.waiting||!(timerActive()||swActive()))return;if(sw)T.swStart=Date.now();else T.endAt=Date.now()+T.left*1000;T.running=true;tsave();}
  else if(a==='ext5')return extendTimer(5);
  else if(a==='ext10')return extendTimer(10);
  else if(a==='ext1')return extendTimer(1);
  else if(a==='ext2')return extendTimer(2);
  else if(a==='distract')return distracted();
  else if(a==='bubbleoff'){try{localStorage.setItem('dr_bubble','0');}catch(e){}STATE.bubbleOn=false;toast('🫧 Desktop bubble turned off');updFloat(true);const b=$('#tPop');if(b)b.innerHTML=bubbleLabel();return;}
  else if(a==='focuspage'){try{window.focus();}catch(e){}if(STATE.view!=='focus')go('focus');return;}
  else if(a==='skip'){if(T.mode!=='timer')return;if(T.phase==='work'||T.phase==='rev')return finishEarly();if(!(T.phase==='break'||T.phase==='long'))return;T.session++;beginWork();}
  if(['start','go','skip','resume'].includes(a))clearPhaseAlerts();
  refreshFocusViews();updFloat(true);updPip(true);}
let _pushBusy=false;
/* 📚 today's focused minutes = saved sessions + the one running now (for the bubble's "today / goal" line) */
function todayMin(){const now=Date.now();if(now-(STATE.todayAt||0)>60000){STATE.todayAt=now;const d=ld(new Date());
    api('/api/sessions?from='+d+'&to='+d).then(ss=>{STATE.todaySaved=ss.reduce((a,x)=>a+x.minutes,0);}).catch(()=>{});}
  let live=0;if(T.mode==='timer'&&T.phase==='work'&&!T.waiting&&timerActive())live=Math.max(0,phaseLen()-remaining())/60;else if(T.mode==='stopwatch'&&swActive())live=swElapsed()/60;
  return Math.round((STATE.todaySaved||0)+live);}
async function pushTimerState(){
  if(_pushBusy||!S)return;_pushBusy=true;
  const act=timerActive()||swActive(),work=T.mode==='timer'&&T.phase==='work';
  const st={mode:T.mode,phase:T.phase,running:!!T.running,waiting:!!T.waiting,active:act,label:T.label||'',session:T.session,sessions:C().sessions,
    endAt:T.endAt||0,left:T.left||0,total:timerActive()?phaseLen():C().work*60,swStart:T.swStart||0,swAcc:T.swAcc||0,display:displayTime(),work,today_min:todayMin(),goal_min:Math.round(todayTarget()*60),key:(T.startDate||'')+' '+(T.startClock||'')+'/'+(T.ext||0),alert:T.alertAt||0};
  try{const r=await fetch('/api/timerstate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({state:st})});
    if(r.ok){const j=await r.json();(j.cmds||[]).forEach(timerAction);}}catch(e){}
  _pushBusy=false;}
async function bubbleStatus(){try{const st=await api('/api/widget/status');STATE.bubbleOn=!!st.alive;}catch(e){}updFloat(true);const b=$('#tPop');if(b)b.innerHTML=bubbleLabel();return STATE.bubbleOn;}
const bubbleLabel=()=>STATE.bubbleOn?'🫧 Bubble: <b style="color:#30d158">On</b>':'🫧 Bubble: Off';
async function toggleBubble(){if(STATE.bubbleBusy)return toast('🫧 One moment — the bubble is already starting');if(STATE.bubbleOn){try{await api('/api/widget/stop',{});}catch(e){}try{localStorage.setItem('dr_bubble','0');}catch(e){}
    STATE.bubbleOn=false;toast('🫧 Desktop bubble turned off');updFloat(true);const b=$('#tPop');if(b)b.innerHTML=bubbleLabel();return;}
  launchBubble();}
async function launchBubble(silent){if(STATE.bubbleBusy)return;STATE.bubbleBusy=true;try{await _launchBubble(silent);}finally{STATE.bubbleBusy=false;}}
async function _launchBubble(silent){try{const r=await api('/api/widget/launch',{});try{localStorage.setItem('dr_bubble','1');}catch(e){}if(silent)return;
    if(r.already){STATE.bubbleOn=true;updFloat(true);const b=$('#tPop');if(b)b.innerHTML=bubbleLabel();toast('🫧 The bubble is already on — opened its card');return;}
    if(r.ok){toast('🫧 Starting the desktop bubble…');
      for(let k=0;k<15;k++){await new Promise(res=>setTimeout(res,1000));
        let st=null;try{st=await api('/api/widget/status');}catch(e){}
        if(st&&st.alive){STATE.bubbleOn=true;updFloat(true);const b=$('#tPop');if(b)b.innerHTML=bubbleLabel();toast('🫧 Desktop bubble is on — it floats on top of every app');return;}
        if(st&&st.error&&k>=3){toast('🫧 The bubble could not start: '+st.error,'err');return;}}
      toast('🫧 The bubble is taking long to connect. If you don\'t see the clock, click 🫧 again.','err');return;}toast(r.ok?'🫧 Desktop bubble started — it floats over every app':'Could not start the bubble (is tools/timer_widget.pyw there?)',r.ok?'':'err');}catch(e){toast(e.message,'err');}}
/* ---------- 🪟 pop-out timer (Dec 4, his ask): always-on-top window above other apps (Document Picture-in-Picture) ---------- */
let _pipKey='';
async function popOut(){
  if(STATE.pip){try{STATE.pip.focus();}catch(e){}return;}
  if(!('documentPictureInPicture' in window))return toast('Pop-out needs Microsoft Edge or Chrome 116+. Update the browser and try again.','err');
  try{
    /* compact pill, same look as the in-app floater (Dec 5, his ask); preferInitialWindowPlacement = use this size, not the last one */
    const pip=await window.documentPictureInPicture.requestWindow({width:360,height:84,preferInitialWindowPlacement:true});
    const st=pip.document.createElement('style');
    st.textContent=`*{box-sizing:border-box}html,body{margin:0;height:100%}
      body{font-family:"Segoe UI",system-ui,sans-serif;color:#fff;background:#1c1b33;display:flex;align-items:center;justify-content:center;user-select:none;overflow:hidden}
      .pill{display:flex;align-items:center;gap:12px;padding:10px 12px 10px 14px;width:100%;height:100%;border:2px solid rgba(10,132,255,.55);border-radius:14px;background:linear-gradient(135deg,rgba(94,92,230,.28),rgba(28,27,51,.95) 60%)}
      body.brk .pill{border-color:rgba(48,209,88,.7);background:linear-gradient(135deg,rgba(48,209,88,.22),rgba(20,30,26,.95) 60%)}
      body.last5 .pill{border-color:#ff9f0a;background:linear-gradient(135deg,rgba(255,159,10,.3),rgba(40,26,10,.95) 60%)}
      .e{font-size:22px}.pill.mini{gap:8px;padding:8px 10px;justify-content:center}.pill.mini .t{font-size:22px}.m{flex:1;min-width:0}.t{font-size:24px;font-weight:700;font-variant-numeric:tabular-nums;line-height:1.1}
      .l{font-size:11.5px;opacity:.7;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
      .b{display:flex;gap:6px}button{border:0;border-radius:10px;padding:7px 11px;font-size:13px;font-weight:700;cursor:pointer;background:#0a84ff;color:#fff;white-space:nowrap}
      button.g{background:rgba(255,255,255,.16)}button.hot{background:#ff9f0a;color:#1d1d1f}`;
    pip.document.head.appendChild(st);pip.document.title='Focus timer';
    STATE.pip=pip;_pipKey='';
    pip.addEventListener('pagehide',()=>{STATE.pip=null;_pipKey='';updFloat(true);});
    updPip(true);updFloat(true);
  }catch(e){toast('Could not open the pop-out: '+e.message,'err');}
}
function updPip(force){
  const pip=STATE.pip;if(!pip)return;const d=pip.document;
  const sw=T.mode==='stopwatch',act=timerActive()||swActive(),work=T.mode==='timer'&&T.phase==='work';
  const last5=work&&!T.waiting&&T.running&&remaining()<=300,brk=T.phase==='break'||T.phase==='long';
  d.body.classList.toggle('brk',brk);d.body.classList.toggle('last5',last5);
  const key=[T.mode,T.phase,T.running,T.waiting,act,last5,T.label,T.session,!!STATE.pipMini].join('|');
  if(key!==_pipKey||force){_pipKey=key;
    const lbl=!act?'Ready to focus':sw?'Stopwatch':work?`Session ${T.session}/${C().sessions}`:'Break';
    let btns='';
    if(!act)btns='<button data-p="start" title="Start">▶</button>';
    else if(T.waiting)btns=`<button data-p="go">${work?'▶ Start':'☕ Break'}</button>`;
    else btns=(T.running?'<button class="g" data-p="pause" title="Pause">⏸</button>':'<button data-p="resume" title="Resume">▶</button>')+(work?`<button class="${last5?'hot':'g'}" data-p="ext5" title="Add 5 min">+5</button>`:'');
    if(STATE.pipMini){d.body.innerHTML=`<div class="pill mini"><span class="e">${brk?'☕':T.running?'⏱️':'⏸'}</span><div class="t" id="pt"></div><button class="g" data-p="grow" title="Show controls">⤢</button></div>`;}
    else d.body.innerHTML=`<div class="pill"><span class="e">${brk?'☕':'⏱️'}</span><div class="m"><div class="t" id="pt"></div><div class="l">${esc(lbl)}${T.label?' · '+esc(T.label):''}${T.waiting?' · waiting':!T.running&&act?' · paused':''}</div></div><div class="b">${btns}<button class="g" data-p="shrink" title="Shrink to just the time">➖</button></div></div>`;
    d.querySelectorAll('[data-p]').forEach(b=>b.onclick=()=>{const a=b.dataset.p;
      if(a==='shrink'||a==='grow'){STATE.pipMini=a==='shrink';try{pip.resizeTo(STATE.pipMini?170:360,STATE.pipMini?84:84);}catch(e){}return updPip(true);}
      if(a==='start'){T.mode='timer';T.session=1;beginWork();}
      else if(a==='go')startWaiting();
      else if(a==='pause'){if(sw)T.swAcc=swElapsed();else T.left=remaining();T.running=false;tsave();}
      else if(a==='resume'){if(sw)T.swStart=Date.now();else T.endAt=Date.now()+T.left*1000;T.running=true;tsave();}
      else if(a==='ext5')return extendTimer(5);
      refreshFocusViews();updFloat(true);updPip(true);});}
  const tEl=d.getElementById('pt');if(tEl)tEl.textContent=displayTime();
}
/* ---------- floating mini timer on every page except Focus (Dec 1, his ask) ---------- */
let _floatKey='';
function updFloat(force){
  if(!S||$('#app').hidden){const f0=$('#tfloat');if(f0)f0.hidden=true;_floatKey='';return;}
  let f=$('#tfloat');
  if(!f){f=document.createElement('div');f.id='tfloat';f.className='glass';document.body.appendChild(f);
    /* drag anywhere (Dec 1, his ask); position remembered */
    const place=(x,y)=>{x=Math.max(6,Math.min(window.innerWidth-f.offsetWidth-6,x));y=Math.max(6,Math.min(window.innerHeight-f.offsetHeight-6,y));
      f.style.left=x+'px';f.style.top=y+'px';f.style.right='auto';f.style.bottom='auto';return {x,y};};
    try{const p=JSON.parse(localStorage.getItem('dr_float')||'null');if(p)setTimeout(()=>place(p.x,p.y),0);}catch(e){}
    let drag=null;
    f.addEventListener('pointerdown',e=>{if(e.target.closest('button'))return;const r=f.getBoundingClientRect();drag={dx:e.clientX-r.left,dy:e.clientY-r.top,sx:e.clientX,sy:e.clientY,moved:false,pid:e.pointerId};});
    f.addEventListener('pointermove',e=>{if(!drag)return;if(!drag.moved&&Math.abs(e.clientX-drag.sx)+Math.abs(e.clientY-drag.sy)<5)return;if(!drag.moved){try{f.setPointerCapture(drag.pid);}catch(_){}}drag.moved=true;f.classList.add('dragging');place(e.clientX-drag.dx,e.clientY-drag.dy);});
    f.addEventListener('pointerup',()=>{if(!drag)return;if(drag.moved){const r=f.getBoundingClientRect();try{localStorage.setItem('dr_float',JSON.stringify({x:r.left,y:r.top}));}catch(e){}f._justDragged=true;setTimeout(()=>{f._justDragged=false;},50);}drag=null;f.classList.remove('dragging');});
    window.addEventListener('resize',()=>{if(f.style.left){const r=f.getBoundingClientRect();place(r.left,r.top);}});}
  if(STATE.view==='focus'||STATE.bubbleOn||!(S.app||{}).mini_timer){f.hidden=true;_floatKey='';return;}  /* off by default (Dec 19, his ask): the desktop bubble + Focus page are enough */  /* desktop bubble on = it replaces the in-app floater */
  f.hidden=false;
  const sw=T.mode==='stopwatch',act=timerActive()||swActive(),work=T.mode==='timer'&&T.phase==='work';
  const last5=work&&!T.waiting&&remaining()<=300;
  let fmin=false;try{fmin=localStorage.getItem('dr_fmin')==='1';}catch(e){}
  const key=[T.mode,T.phase,T.running,T.waiting,act,last5,T.label,fmin].join('|');f.classList.toggle('mini',fmin);
  f.classList.toggle('brk',T.phase==='break'||T.phase==='long');f.classList.toggle('run',!!T.running);f.classList.toggle('last5',last5);
  if(key===_floatKey&&!force)return;_floatKey=key;
  const lbl=!act?'Ready to focus':sw?'Stopwatch':T.phase==='work'?`Session ${T.session}/${C().sessions}`:T.phase==='rev'?'📝 Revision':'Break';
  let btns='';
  if(!act)btns=`<button data-f="start" title="Start a focus session">▶</button>`;
  else if(T.waiting)btns=`<button data-f="go">${T.phase==='work'?'▶ Start':T.phase==='rev'?'📝 Revise':'☕ Break'}</button>`;
  else btns=(T.running?`<button data-f="pause" title="Pause">⏸</button>`:`<button data-f="resume" title="Resume">▶</button>`)+(work?`<button data-f="ext5" class="${last5?'hot':''}" title="Add 5 min">+5</button>`:'');
  btns+=`<button data-f="pop" class="ghost ${STATE.bubbleOn?'bubon':''}" title="Desktop bubble is ${STATE.bubbleOn?'ON — click to turn it off':'OFF — click to turn it on'}">🫧</button><button data-f="min" class="ghost" title="Shrink to a bubble">➖</button>`;
  if(fmin){f.innerHTML=`<div class="tf-bubble" data-f="expand" title="Tap to open the timer · drag to move"><span class="tf-bemo">${T.phase==='break'||T.phase==='long'?'☕':T.running?'⏱️':'⏸'}</span><span class="tf-bt" data-tt>${displayTime()}</span></div>`;
    f.querySelector('[data-f="expand"]').onclick=()=>{if(f._justDragged)return;try{localStorage.setItem('dr_fmin','0');}catch(e){}updFloat(true);};return;}
  f.innerHTML=`<div class="tf-main" data-f="open" title="Open the Focus page"><span class="tf-emo">${T.phase==='break'||T.phase==='long'?'☕':'⏱️'}</span><div><div class="tf-time" data-tt>${displayTime()}</div><div class="tf-lbl">${esc(lbl)}${T.label?' · '+esc(T.label):''}${T.waiting?' · waiting':!T.running&&act?' · paused':''}</div></div></div><div class="tf-btns">${btns}</div>`;
  f.querySelectorAll('[data-f]').forEach(b=>b.onclick=e=>{e.stopPropagation();const a=b.dataset.f;
    if(a==='open'){if(f._justDragged)return;return go('focus');}
    if(a==='pop')return toggleBubble();
    if(a==='desk')return launchBubble();
    if(a==='min'){try{localStorage.setItem('dr_fmin','1');}catch(e){}return updFloat(true);}
    if(a==='start'){T.mode='timer';T.session=1;beginWork();}
    else if(a==='go')startWaiting();
    else if(a==='pause'){if(sw)T.swAcc=swElapsed();else T.left=remaining();T.running=false;tsave();}
    else if(a==='resume'){if(sw)T.swStart=Date.now();else T.endAt=Date.now()+T.left*1000;T.running=true;tsave();}
    else if(a==='ext5')return extendTimer(5);
    refreshFocusViews();updFloat(true);});
}
function refreshFocusViews(){if(STATE.view==='focus'&&!STATE.editing)vFocus($('#main'));else if(STATE.view==='today')renderMini();}
function renderMini(){
  const el=$('#focusmini');if(!el)return;const sw=T.mode==='stopwatch',act=timerActive()||swActive();
  el.innerHTML=`<div class="row between" style="margin-top:0"><h3 style="margin:0">Focus</h3><button class="ghost" id="openf">Open timer →</button></div>
   <div class="timer ${T.running?'running':''}" data-tt>${displayTime()}</div>
   <div class="lbl center">${act?(sw?'Stopwatch':T.phase==='work'?`Session ${T.session} of ${C().sessions}`:T.phase==='rev'?'📝 Revision':'Break')+(T.label?' · '+esc(T.label):'')+(T.running?'':T.waiting?' · waiting for you':' · paused'):`${C().work} min × ${C().sessions} sessions ready`}</div>
   <div class="row center"><button id="miniBtn">${!act?'▶ Start':T.running?'⏸ Pause':T.waiting?waitLabel():'▶ Resume'}</button></div>`;
  $('#openf').onclick=()=>go('focus');
  $('#miniBtn').onclick=()=>{
    if(!act){if(sw){go('focus');return;}T.session=1;beginWork();}
    else if(T.running){if(sw){T.swAcc=swElapsed();}else{T.left=remaining();}T.running=false;tsave();}
    else if(!sw&&T.waiting){startWaiting();}
    else{if(sw){T.swStart=Date.now();}else{T.endAt=Date.now()+T.left*1000;}T.running=true;tsave();}
    renderMini();};
}
async function vFocus(m){
  const c=C(),today=ld(new Date()),ss=await api(`/api/sessions?from=${today}&to=${today}`);
  const doneMin=ss.reduce((a,x)=>a+x.minutes,0),tgt=todayTarget(),sw=T.mode==='stopwatch',act=timerActive()||swActive();
  const circ=2*Math.PI*136,longs=Math.floor((c.sessions-1)/c.long_every);
  const totalPlan=c.work*c.sessions+c.break*(c.sessions-1-longs)+c.long_break*longs;
  const finish=hhmm(new Date(Date.now()+totalPlan*60000));
  const phaseTxt=sw?(T.running?'Stopwatch running':swActive()?'Paused':'Stopwatch'):!act?'Ready to focus':phaseName()+(T.running?'':T.waiting?' · waiting for you':' · paused');
  const labels=[...new Set([...c.labels,...(T.label&&!c.labels.includes(T.label)?[T.label]:[])])];
  const step=(k,label,unit)=>`<div class="stepper"><span>${label}</span><div class="stepctl"><button class="ghost" data-step="${k}" data-d="-1">−</button><input class="stepin" type="number" data-in="${k}" value="${c[k]}"><button class="ghost" data-step="${k}" data-d="1">＋</button></div><span class="lbl">${unit}</span></div>`;
  let ctrls='';
  if(!sw){if(!act)ctrls='<button id="tStart">▶ Start</button>';
    else ctrls=(T.running?'<button id="tPause">⏸ Pause</button>':T.waiting?`<button id="tGo">${waitLabel()}</button>`:'<button id="tResume">▶ Resume</button>')+(T.phase==='work'&&!T.waiting&&remaining()<=300?`<button class="ghost hotext" id="tExt1">➕ 1 min</button><button class="ghost hotext" id="tExt2">➕ 2 min</button>`:'')+(T.phase==='work'&&!T.waiting?`<button class="ghost ${remaining()<=300?'hotext':''}" id="tExt5">➕ 5 min</button><button class="ghost ${remaining()<=300?'hotext':''}" id="tExt10">➕ 10 min</button>`:'')+(T.phase==='work'&&!T.waiting?'<button class="ghost" id="tDone" title="Work done? End this session now and move on">⏭ Finish early</button>':'')+(T.phase==='rev'&&!T.waiting?'<button class="ghost" id="tDone">⏭ Skip revision</button>':'')+(T.phase==='break'||T.phase==='long'?'<button class="ghost" id="tSkip">⏭ Skip break</button>':'')+'<button class="ghost" id="tCancel">✕ Cancel</button>';}
  else{if(!swActive())ctrls='<button id="sStart">▶ Start</button>';
    else ctrls=(T.running?'<button id="sPause">⏸ Pause</button>':'<button id="sResume">▶ Resume</button>')+'<button class="ok" id="sStop">■ Stop &amp; save</button>'+(!T.running?'<button class="ghost" id="sDiscard">✕ Discard</button>':'');}
  const showHit=(T.phase==='work'&&!sw)||(sw&&T.running);
  m.innerHTML=`<div class="view">
   <div class="row between" style="margin-top:0"><h1 class="page">Focus</h1><div class="pill glass">${(doneMin/60).toFixed(1)} / ${tgt} h today</div></div>
   <div class="row center"><div class="seg" style="width:270px"><button data-mode="timer" class="${!sw?'on':''}">Timer</button><button data-mode="stopwatch" class="${sw?'on':''}">Stopwatch</button></div></div>
   <div class="row center"><span class="lbl">Label</span><select id="flabel" style="min-width:160px"><option value="">Unlabelled</option>${labels.map(l=>`<option ${l===T.label?'selected':''}>${esc(l)}</option>`).join('')}<option value="__new">＋ New label…</option></select>
    <input id="fnote" style="min-width:280px" placeholder="📝 Session note (optional) — what you'll work on, e.g. lessons 113–120. Saved with this session in Statistics" title="Saved with the session; shows in Statistics and Today's sessions" value="${esc(T.note)}"></div>
   <div class="lbl center" style="margin-top:6px">Beat distractions!</div>
   <div class="bigwrap"><svg width="300" height="300" viewBox="0 0 300 300"><circle cx="150" cy="150" r="136" class="ringbg" style="stroke-width:8"/>
     <circle id="bigring" data-c="${circ}" cx="150" cy="150" r="136" fill="none" stroke="${T.phase==='break'||T.phase==='long'?'var(--ok)':'var(--acc)'}" stroke-width="8" stroke-linecap="round" stroke-dasharray="${circ}" stroke-dashoffset="${circ}" transform="rotate(-90 150 150)"/></svg>
    <div class="bigcenter"><div class="bigtime" data-tt>${displayTime()}</div><div class="lbl">${phaseTxt}</div>
     ${showHit?`<button class="ghost hitme" id="hit">Hit me when you are distracted · <b id="dcount">${T.distractions}</b></button>`:''}</div></div>
   <div class="row center">${ctrls}<button class="ghost ${STATE.bubbleOn?'bubon':''}" id="tPop" title="Borderless always-on-top timer that floats over every app — click to turn on/off">${bubbleLabel()}</button></div>
   <div class="glass card noisebar"><span class="tipbadge">🎧 Focus sound</span><div class="row" style="margin:0;gap:6px;flex-wrap:wrap">${soundList().map(([k,l])=>`<button class="chip ${((STATE.noise||{}).kind||'off')===k?'on':''}" data-noise="${esc(k)}" title="${k==='off'?'No sound':k.startsWith('file:')?'Your file in Dream App/sounds — plays while a focus session runs':k.startsWith('yt:')?'YouTube stream — plays while a focus session runs (right-click to remove)':'Generated noise — plays while a focus session runs'}">${esc(l)}</button>`).join('')}
     <button class="chip" id="ytadd" title="Add a YouTube link: a lofi stream, 10-hour rain with birds, river, crickets…">➕ YouTube</button>
     <button class="chip" id="sndhelp" title="Use your own recordings">📁 My files</button></div>
    <input type="range" id="nvol" min="0" max="1" step="0.05" value="${(STATE.noise||{}).vol??.35}" title="Volume"><label class="swrow" style="margin:0" title="Keep playing during breaks and when no session runs"><input type="checkbox" role="switch" id="nalw" ${(STATE.noise||{}).always?'checked':''}><span class="lbl">always</span></label></div>
   ${(STATE.tips||[]).length?`<div class="glass card tipbar"><span class="tipbadge">${T.phase==='break'||T.phase==='long'?'🧱 Habit':'🎯 Study rule'}</span><span id="tipline">${mdi(T.phase==='break'||T.phase==='long'?tipFrom(/habit/i):tipFrom(/study/i))}</span><button class="ghost" id="tipNext" title="Another tip">🔀</button></div>`:''}
   ${!sw&&!act?`<div class="lbl center">Timer will finish at <b>${finish}</b> · ${fmtMin(totalPlan)} total</div>
    <div class="glass card" style="max-width:640px;margin:16px auto">${step('work','Work','minutes')}${step('sessions','Sessions','sessions')}${step('break','Break','minutes')}${step('long_every','Long break','every N sessions')}${step('long_break','Long break duration','minutes')}${step('revision','📝 Revision after each session','minutes · 0 = off')}</div>`:''}
   <div class="glass card" style="max-width:640px;margin:16px auto"><div class="row between" style="margin-top:0"><h3 style="margin:0">Today's sessions</h3><span class="lbl">${ss.length} · ${fmtMin(doneMin)}</span></div>
    ${ss.slice().reverse().map(x=>`<div class="srow"><b>${x.start}</b><span>${x.label?`<span class="tag2">${esc(x.label)}</span> `:''}${esc(x.note)}</span><span>${x.minutes} min</span><span class="lbl">${x.distractions} distr.</span></div>`).join('')||'<div class="lbl">No sessions yet today — start one.</div>'}</div></div>`;
  timerTick();
  const LIM={work:[1,180,5],sessions:[1,12,1],break:[0,60,1],long_every:[1,12,1],long_break:[0,90,5],revision:[0,30,1]};if(c.revision==null)c.revision=0;
  m.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>{const k=b.dataset.step,[lo,hi,st]=LIM[k];c[k]=Math.max(lo,Math.min(hi,c[k]+(+b.dataset.d)*st));vFocus(m);
    clearTimeout(_saveT);_saveT=setTimeout(async()=>{try{S.timer=await api('/api/timer',c);}catch(e){toast(e.message,'err');}},400);});
  /* typed values (Dec 1, his ask): type a number, Enter or click away to apply */
  m.querySelectorAll('[data-in]').forEach(inp=>{const k=inp.dataset.in,[lo,hi]=LIM[k];inp.min=lo;inp.max=hi;
    inp.onfocus=()=>{STATE.editing=true;inp.select();};
    inp.onkeydown=e=>{if(e.key==='Enter')inp.blur();e.stopPropagation();};
    inp.onchange=async()=>{STATE.editing=false;const v=Math.round(+inp.value);if(!Number.isFinite(v)){inp.value=c[k];return;}c[k]=Math.max(lo,Math.min(hi,v));
      try{S.timer=await api('/api/timer',c);}catch(e){toast(e.message,'err');}vFocus(m);};
    inp.onblur=()=>{STATE.editing=false;};});
  m.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>{if(act)return toast('Finish or cancel the current session first','err');T.mode=b.dataset.mode;tsave();vFocus(m);});
  const lab=$('#flabel'),note=$('#fnote');
  lab.onchange=async()=>{if(lab.value==='__new'){const n=(prompt('New label (e.g. Cloud exam, DSA):')||'').trim().slice(0,24);
      if(n){if(!c.labels.includes(n))c.labels.push(n);T.label=n;tsave();try{S.timer=await api('/api/timer',c);}catch(e){toast(e.message,'err');}}vFocus(m);}
    else{T.label=lab.value;tsave();}};
  note.onfocus=()=>{STATE.editing=true;};note.onblur=()=>{STATE.editing=false;};note.oninput=()=>{T.note=note.value;tsave();};
  const on=(id,fn)=>{const e=$('#'+id);if(e)e.onclick=/^(tStart|tPause|tResume|tGo|tSkip|tDone|tExt1|tExt2|tExt5|tExt10)$/.test(id)?(ev=>{if(actOK(id==='tSkip'||id==='tDone'?'skip':id))fn(ev);}):fn;};
  const pickLabel=()=>lab.value==='__new'?'':lab.value;
  on('tStart',()=>{T.label=pickLabel();T.note=note.value;T.session=1;beginWork();vFocus(m);});
  on('tPause',()=>{T.left=remaining();T.running=false;tsave();vFocus(m);});
  on('tResume',()=>{T.endAt=Date.now()+T.left*1000;T.running=true;tsave();vFocus(m);});
  on('tGo',()=>{startWaiting();vFocus(m);});
  const nz=()=>STATE.noise=STATE.noise||{kind:'off',vol:.35,always:false};
  if(!STATE.soundFiles){api('/api/sounds').then(f=>{STATE.soundFiles=f;if(f.length&&STATE.view==='focus')vFocus(m);}).catch(()=>{STATE.soundFiles=[];});}
  const ya=$('#ytadd');if(ya)ya.onclick=()=>{const u=prompt('Paste a YouTube link (lofi stream, rain + birds, river, crickets…):');const id=ytId(u);if(!id)return u&&toast('That doesn’t look like a YouTube link','err');
    const name=(prompt('Name it (e.g. Rain + birds):','')||'').trim().slice(0,30)||'YouTube '+id.slice(0,4);stations().push({id,name});nz().kind='yt:'+id;STATE.previewUntil=Date.now()+15000;uiSave();noiseTick();vFocus(m);};
  const sh=$('#sndhelp');if(sh)sh.onclick=()=>notify('Put your own sound files (.mp3 .ogg .wav .m4a) in the folder Dream App\\sounds — rain with birds, river, crickets, lofi tracks. Free recordings: pixabay.com/sound-effects or freesound.org (check the licence). They show up here as 🎵 buttons after a refresh.',{title:'🎧 Your own focus sounds',icon:'📁',sticky:false});
  m.querySelectorAll('[data-noise^="yt:"]').forEach(b=>b.oncontextmenu=e=>{e.preventDefault();const id=b.dataset.noise.slice(3);if(!confirm('Remove this YouTube sound?'))return;
    STATE.stations=stations().filter(x=>x.id!==id);if(nz().kind===b.dataset.noise){STATE.noise.kind='off';stopNoise();}uiSave();vFocus(m);});
  m.querySelectorAll('[data-noise]').forEach(b=>b.onclick=()=>{nz().kind=b.dataset.noise;uiSave();
    if(b.dataset.noise!=='off'&&!(T.running&&T.phase==='work')&&!STATE.noise.always){STATE.previewUntil=Date.now()+15000;noiseTick();toast('🎧 15-second preview — it plays while you focus');}
    else noiseTick();m.querySelectorAll('[data-noise]').forEach(x=>x.classList.toggle('on',x===b));});
  const nv=$('#nvol');if(nv)nv.oninput=()=>{nz().vol=+nv.value;if(SND.gain)SND.gain.gain.value=+nv.value;uiSave();};
  const na=$('#nalw');if(na)na.onchange=()=>{nz().always=na.checked;uiSave();noiseTick();};
  on('tExt1',()=>extendTimer(1));on('tExt2',()=>extendTimer(2));on('tExt5',()=>extendTimer(5));on('tExt10',()=>extendTimer(10));on('tPop',()=>toggleBubble());
  on('tipNext',()=>{const brk=T.phase==='break'||T.phase==='long';$('#tipline').innerHTML=mdi(brk?tipFrom(/habit/i):tipFrom(/study|money|habit/i));});
  on('tSkip',()=>{T.session++;beginWork();vFocus(m);});
  on('tDone',async()=>{await finishEarly();vFocus(m);});
  on('tCancel',async()=>{if(T.phase==='work'){const done=(phaseLen()-remaining())/60;if(done>=1&&confirm(`Save the ${Math.round(done)} min you already focused?`))await recordSession(done,'timer');}resetTimer(true);vFocus(m);});
  on('sStart',()=>{const n=new Date();T.mode='stopwatch';T.startClock=hhmm(n);T.startDate=ld(n);T.distractions=0;T.swAcc=0;T.swStart=Date.now();T.running=true;T.label=pickLabel();T.note=note.value;tsave();vFocus(m);});
  on('sPause',()=>{T.swAcc=swElapsed();T.running=false;tsave();vFocus(m);});
  on('sResume',()=>{T.swStart=Date.now();T.running=true;tsave();vFocus(m);});
  on('sStop',async()=>{const mins=swElapsed()/60;T.swAcc=mins*60;T.running=false;if(mins>=1){await recordSession(mins,'stopwatch');toast(`✓ Saved ${Math.round(mins)} min`);}else toast('Under a minute — not saved');resetTimer(true);vFocus(m);});
  on('sDiscard',()=>{if(confirm('Discard this stopwatch session?')){resetTimer(true);vFocus(m);}});
  on('hit',distracted);
}

/* ---------- statistics (History · Work statistics · Focus analysis) ---------- */
const STS={tab:'history',range:'weekly',offset:0,from:'',to:''};
function rangeDates(){
  const now=new Date();let f,t,label;
  if(STS.range==='daily'){const d=new Date(now);d.setDate(d.getDate()+STS.offset);f=t=ld(d);label=STS.offset===0?'Today':STS.offset===-1?'Yesterday':d.toDateString();}
  else if(STS.range==='weekly'){const d=new Date(now);d.setDate(d.getDate()-((d.getDay()+6)%7)+7*STS.offset);const e=new Date(d);e.setDate(d.getDate()+6);f=ld(d);t=ld(e);
    label=STS.offset===0?'This week':STS.offset===-1?'Last week':`${d.toDateString().slice(4,10)} – ${e.toDateString().slice(4,10)}`;}
  else if(STS.range==='monthly'){const d=new Date(now.getFullYear(),now.getMonth()+STS.offset,1),e=new Date(d.getFullYear(),d.getMonth()+1,0);f=ld(d);t=ld(e);
    label=STS.offset===0?'This month':d.toLocaleString([],{month:'long',year:'numeric'});}
  else{f=STS.from||ld(new Date(now.getTime()-6*864e5));t=STS.to||ld(now);if(t<f)[f,t]=[t,f];label='Custom range';}
  return {f,t,label};
}
function daysBetween(f,t){const out=[],d=new Date(f+'T00:00:00'),e=new Date(t+'T00:00:00');while(d<=e&&out.length<400){out.push(ld(d));d.setDate(d.getDate()+1);}return out;}
function bars(items){const max=Math.max(1,...items.map(i=>i.v)),showV=items.length<=14;
  return `<div class="bars">${items.map(i=>`<div class="barcol" title="${esc(i.title||'')}">${showV?`<div class="barval">${i.v?fmtMin(i.v):''}</div>`:''}<div class="bar2" style="height:${i.v?Math.max(3,Math.round(84*i.v/max)):0}%"></div><div class="barlbl">${esc(i.label)}</div></div>`).join('')}</div>`;}
async function vStats(m){
  const R=rangeDates(),ss=await api(`/api/sessions?from=${R.f}&to=${R.t}`);
  const total=ss.reduce((a,x)=>a+x.minutes,0),dist=ss.reduce((a,x)=>a+x.distractions,0),n=ss.length;
  const head=`<h1 class="page">Statistics</h1><div class="tabs">${[['history','History'],['work','Work statistics'],['analysis','Focus analysis']].map(([k,l])=>`<div data-tab="${k}" class="${STS.tab===k?'on':''}">${l}</div>`).join('')}</div>
   <div class="row">${['daily','weekly','monthly','custom'].map(r=>`<button class="chip ${STS.range===r?'on':''}" data-range="${r}">${r[0].toUpperCase()+r.slice(1)}</button>`).join('')}</div>
   <div class="row between">${STS.range!=='custom'?'<button class="ghost" id="prev">‹</button>':'<span></span>'}<b>${esc(R.label)}</b>${STS.range!=='custom'?`<button class="ghost" id="next" ${STS.offset>=0?'disabled':''}>›</button>`:'<span></span>'}</div>
   ${STS.range==='custom'?`<div class="row center"><input type="date" id="cf" value="${R.f}"> → <input type="date" id="ct" value="${R.t}"></div>`:''}`;
  let body='';
  if(STS.tab==='history'){
    const byDay={};ss.forEach(x=>{(byDay[x.date]=byDay[x.date]||[]).push(x);});
    let hchart;
    if(STS.range==='daily'){const hrs=Array(24).fill(0);ss.forEach(x=>{hrs[+x.start.slice(0,2)]+=x.minutes;});hchart=bars(hrs.map((v,h)=>({label:pad(h),v,title:`${pad(h)}:00 · ${fmtMin(v)}`})).slice(6,24));}
    else{const per={};ss.forEach(x=>{per[x.date]=(per[x.date]||0)+x.minutes;});
      hchart=bars(daysBetween(R.f,R.t).map(d=>{const dt=new Date(d+'T00:00:00');return {label:STS.range==='weekly'?dt.toDateString().slice(0,3):String(dt.getDate()),v:per[d]||0,title:`${dt.toDateString()} · ${fmtMin(per[d]||0)}`};}));}
    const byL={};ss.forEach(x=>{const k=x.label||'Unlabelled';byL[k]=(byL[k]||0)+x.minutes;});
    const LC=['#0a84ff','#bf5af2','#30d158','#ff9f0a','#ff375f','#64d2ff','#ffd60a'];let acc=0;
    const ents=Object.entries(byL).sort((a,b)=>b[1]-a[1]);
    const donut=total?`<svg viewBox="0 0 42 42" width="130" height="130">${ents.map(([k,v],i)=>{const p=100*v/total,s=`<circle cx="21" cy="21" r="15.915" fill="none" stroke="${LC[i%LC.length]}" stroke-width="6" stroke-dasharray="${p} ${100-p}" stroke-dashoffset="${25-acc}"/>`;acc+=p;return s;}).join('')}<text x="21" y="23" text-anchor="middle" font-size="6" font-weight="700" fill="currentColor">${(total/60).toFixed(1)}h</text></svg>`:'';
    const tgtH=STS.range==='daily'?todayTarget():STS.range==='weekly'?S.targets.weekday*5+S.targets.sat+S.targets.sun:0;
    const head2=`<div class="grid">
      <div class="glass card stat"><div class="bigemo">⏱️</div><div><div class="lbl">Focused</div><div class="strong xl">${fmtMin(total)}</div>${tgtH?`<div class="lbl">🎯 target ${tgtH}h · ${Math.round(100*total/60/tgtH)}%</div>`:''}</div></div>
      <div class="glass card stat"><div class="bigemo">🍅</div><div><div class="lbl">Sessions</div><div class="strong xl">${n}</div></div></div>
      <div class="glass card stat"><div class="bigemo">🧘</div><div><div class="lbl">Distractions</div><div class="strong xl">${dist}</div></div></div>
      <div class="glass card stat"><div class="bigemo">📅</div><div><div class="lbl">Active days</div><div class="strong xl">${Object.keys(byDay).length}</div></div></div></div>
     <div class="two"><div class="glass card"><h3>📊 ${STS.range==='daily'?'By hour':'By day'}</h3>${hchart}</div>
      <div class="glass card"><h3>🏷️ By label</h3><div class="donutrow">${donut}<div>${ents.map(([k,v],i)=>`<div class="legend"><i style="background:${LC[i%LC.length]}"></i>${esc(k)} <b>${fmtMin(v)}</b> <span class="lbl">${Math.round(100*v/total)}%</span></div>`).join('')||'<div class="lbl">No sessions yet.</div>'}</div></div></div></div>
     <h3 style="margin:18px 0 6px">🗂️ Sessions</h3>`;
    body=Object.keys(byDay).sort().reverse().map(d=>{const items=byDay[d],dm=items.reduce((a,x)=>a+x.minutes,0);
      return `<div class="dayhdr">${new Date(d+'T00:00:00').toDateString()} <span class="lbl">· ${fmtMin(dm)} · ${items.length} session${items.length===1?'':'s'}</span></div>`+
        items.map(x=>`<div class="srow"><b>${x.start}</b><span>${x.label?`<span class="tag2">${esc(x.label)}</span> `:''}${esc(x.note)}${x.mode==='manual'?' <span class="lbl">(added)</span>':''}</span><span style="text-align:right"><b>${x.minutes} min</b><br><span class="lbl">${x.distractions} distractions</span></span><button class="icon" data-delsess="${x.id}" title="Delete">🗑️</button></div>`).join('');}).join('');
    body=`${head2}<div class="glass card">${body||'<div class="lbl">No sessions in this range.</div>'}</div><div id="addform"></div><button class="fab" id="fab" title="Add a session manually">＋</button>`;
  }else if(STS.tab==='work'){
    let chart;
    if(STS.range==='daily'){const hrs=Array(24).fill(0);ss.forEach(x=>{hrs[+x.start.slice(0,2)]+=x.minutes;});
      const lo=Math.min(6,...ss.map(x=>+x.start.slice(0,2))),hi=Math.max(22,...ss.map(x=>+x.start.slice(0,2)));
      chart=bars(hrs.map((v,h)=>({label:pad(h),v,title:`${pad(h)}:00 · ${fmtMin(v)}`})).slice(lo,hi+1));}
    else{const per={};ss.forEach(x=>{per[x.date]=(per[x.date]||0)+x.minutes;});
      chart=bars(daysBetween(R.f,R.t).map(d=>{const dt=new Date(d+'T00:00:00');return {label:STS.range==='weekly'?dt.toDateString().slice(0,3):String(dt.getDate()),v:per[d]||0,title:`${dt.toDateString()} · ${fmtMin(per[d]||0)}`};}));}
    const byL={};ss.forEach(x=>{const k=x.label||'Unlabelled';byL[k]=(byL[k]||0)+x.minutes;});
    const lrows=Object.entries(byL).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`<div class="hbar"><span>${esc(k)}</span><div class="track2"><i style="width:${total?100*v/total:0}%"></i></div><span>${fmtMin(v)} · ${total?Math.round(100*v/total):0}%</span></div>`).join('');
    const days=Math.max(1,daysBetween(R.f,R.t).length);
    body=`<div class="grid"><div class="glass card stat">${ic('timer','#ff9f0a',40)}<div><div class="lbl">Total focus</div><div class="strong xl">${fmtMin(total)}</div></div></div>
     <div class="glass card stat">${ic('repeat','#bf5af2',40)}<div><div class="lbl">Sessions</div><div class="strong xl">${n}</div></div></div>
     <div class="glass card stat">${ic('ruler','#32ade6',40)}<div><div class="lbl">Avg session</div><div class="strong xl">${n?fmtMin(total/n):'—'}</div></div></div>
     <div class="glass card stat">${ic('cal','#ff375f',40)}<div><div class="lbl">Daily average</div><div class="strong xl">${fmtMin(total/days)}</div></div></div></div>
     <div class="glass card"><h3>${STS.range==='daily'?'By hour':'By day'}</h3>${chart}</div>
     <div class="glass card"><h3>By label</h3>${lrows||'<div class="lbl">No sessions in this range.</div>'}</div>`;
  }else{
    const clean=ss.filter(x=>!x.distractions).length,hrsF=total/60,hr=Array(24).fill(0);ss.forEach(x=>{hr[+x.start.slice(0,2)]+=x.minutes;});
    const best=hr.indexOf(Math.max(...hr)),score=n?Math.round(100*clean/n):0;
    const recent=await api(`/api/sessions?from=${ld(new Date(Date.now()-120*864e5))}&to=${ld(new Date())}`),daysSet=new Set(recent.map(x=>x.date));
    let streak=0;const d=new Date();if(!daysSet.has(ld(d)))d.setDate(d.getDate()-1);while(daysSet.has(ld(d))){streak++;d.setDate(d.getDate()-1);}
    body=`<div class="grid">
     <div class="glass card stat"><div class="ringwrap">${ring(score/100,score>=80?'var(--ok)':score>=50?'var(--warn)':'var(--bad)')}<div class="ringval">${score}<small>%</small></div></div><div><div class="lbl">Distraction-free sessions</div><div class="strong">${clean} of ${n}</div></div></div>
     <div class="glass card stat">${ic('target','#ff453a',40)}<div><div class="lbl">Distractions per focus hour</div><div class="strong xl">${hrsF?(dist/hrsF).toFixed(1):'—'}</div></div></div>
     <div class="glass card stat">${ic('flame','#ff6b2c',40)}<div><div class="lbl">Current streak</div><div class="strong xl">${streak} day${streak===1?'':'s'}</div></div></div>
     <div class="glass card stat">${ic('sun','#ff9f0a',40)}<div><div class="lbl">Peak focus hour</div><div class="strong xl">${total?pad(best)+':00':'—'}</div></div></div></div>
     <div class="glass card"><h3>When you focus (minutes, by start hour)</h3>${bars(hr.map((v,h)=>({label:pad(h),v,title:`${pad(h)}:00 · ${fmtMin(v)}`})).slice(5,24))}</div>
     <div class="glass card lbl">${n?`You focus best around <b>${pad(best)}:00</b>. ${score>=80?'Distraction control is strong — give that slot to your hardest topics.':'Try the phone in another room for the next session and watch this % move.'}`:'Run a few sessions and your patterns show up here.'}</div>`;
  }
  m.innerHTML=`<div class="view">${head}${body}</div>`;
  m.querySelectorAll('[data-tab]').forEach(e=>e.onclick=()=>{STS.tab=e.dataset.tab;vStats(m);});
  m.querySelectorAll('[data-range]').forEach(e=>e.onclick=()=>{STS.range=e.dataset.range;STS.offset=0;vStats(m);});
  const pv=$('#prev'),nx=$('#next');if(pv)pv.onclick=()=>{STS.offset--;vStats(m);};if(nx)nx.onclick=()=>{if(STS.offset<0){STS.offset++;vStats(m);}};
  const cf=$('#cf'),ct=$('#ct');if(cf){cf.onchange=()=>{STS.from=cf.value;vStats(m);};ct.onchange=()=>{STS.to=ct.value;vStats(m);};}
  m.querySelectorAll('[data-delsess]').forEach(b=>b.onclick=async()=>{if(!confirm('Delete this session?'))return;await api('/api/sessions',{action:'delete',id:b.dataset.delsess});toast('Deleted');vStats(m);});
  const fab=$('#fab');
  if(fab)fab.onclick=()=>{STATE.editing=true;const now=new Date(),c=C();
    $('#addform').innerHTML=`<div class="glass card"><h3>Add a session</h3><div class="form">
     <label>Date<input type="date" id="aDate" value="${ld(now)}"></label><label>Start<input type="time" id="aStart" value="${hhmm(now)}"></label>
     <label>Minutes<input type="number" id="aMin" min="1" max="600" value="${c.work}"></label><label>Distractions<input type="number" id="aDis" min="0" max="99" value="0"></label>
     <label class="wide">Label<select id="aLab"><option value="">Unlabelled</option>${c.labels.map(l=>`<option>${esc(l)}</option>`).join('')}</select></label><label class="wide">Note<input id="aNote" placeholder="optional"></label></div>
     <div class="row"><button id="aSave">Save session</button><button class="ghost" id="aCancel">Cancel</button></div></div>`;
    $('#addform').scrollIntoView({behavior:'smooth'});
    $('#aCancel').onclick=()=>{STATE.editing=false;$('#addform').innerHTML='';};
    $('#aSave').onclick=async()=>{try{await api('/api/sessions',{action:'add',date:$('#aDate').value,start:$('#aStart').value,minutes:+$('#aMin').value,distractions:+$('#aDis').value,label:$('#aLab').value,note:$('#aNote').value,mode:'manual'});STATE.editing=false;toast('✓ Session added');vStats(m);}catch(e){toast(e.message,'err');}};};
}

/* ---------- today ---------- */
async function vToday(m){
  const d=await api('/api/dashboard'),now=new Date(),h=now.getHours();
  const greet=h<5?'Still up':h<12?'Good morning':h<17?'Good afternoon':'Good evening';
  const dow=now.getDay(),target=dow===6?S.targets.sat:dow===0?S.targets.sun:S.targets.weekday;
  const fh=(d.focus_today||0)/60,pct=target?Math.min(1,fh/target):0,today0=new Date(now.toDateString());
  const ms=(S.milestones||[]).map(x=>{const dt=new Date(x.date+'T00:00:00'),days=Math.ceil((dt-today0)/864e5);
    return `<div class="glass card stat" data-go="settings" title="Edit milestones in Settings"><div class="ringwrap">${ring(Math.max(0,1-days/60),days<=7?'var(--warn)':'var(--acc)')}<div class="ringval">${days}<small>d</small></div></div><div><div class="lbl">${esc(x.label)}</div><div class="cd" data-cd="${cdTarget(x)}" title="Time left, live. Appears in the last 3 days" hidden></div><div class="strong">${dt.toDateString()}${x.time?' · '+esc(x.time):''}</div></div></div>`;}).join('');
  const ws=d.week_stats;
  let ag={rows:[]};try{ag=await api('/api/agenda?date='+ld(now));}catch(e){}
  const pcls=p=>/1/.test(p)?'p1':/2/.test(p)?'p2':/3/.test(p)?'p3':'p0';
  const pemo=p=>/1/.test(p)?'🔥':/2/.test(p)?'💪':/3/.test(p)?'📚':'🔔';
  /* "How exactly" → numbered steps with highlighted times, durations, speeds and log lines (nothing trimmed) */
  const howSteps=h=>{
    /* split on " · " and ". Then/Before/After/Log", but never inside `code` spans */
    const marked2=h.split('`').map((seg,k)=>k%2?seg:seg.replace(/\s+·\s+/g,'\u0001').replace(/\.\s+(Then|Before|After|Log)\b/g,'.\u0001$1')).join('`');
    const parts=marked2.split('\u0001').map(x=>x.trim()).filter(Boolean);
    return parts.map((p,si)=>{let x=mdi(p);
      x=x.replace(/\b(\d{1,2}:\d{2})(\s*[–-]\s*\d{1,2}:\d{2})?/g,'<span class="hc hc-time">🕒 $1$2</span>');
      x=x.replace(/\b(\d+(?:\.\d+)?)\s?(min|mins|h|hours?)\b/g,'<span class="hc hc-dur">⏱️ $1 $2</span>');
      x=x.replace(/\b(\d(?:\.\d+)?×)/g,'<span class="hc hc-speed">⚡ $1</span>');
      x=x.replace(/\bLog\s+(<code>[^<]*<\/code>)/g,'<span class="hc hc-log">📒 Log $1</span>');
      return `<li class="agstep" data-si="${si}"><label class="agck"><input type="checkbox" data-si="${si}"><span class="agbox"></span></label><span class="agtxt">${x}</span></li>`;}).join('');};
  const agenda=`<div class="glass card agenda"><div class="row between" style="margin-top:0"><h3 style="margin:0">📋 Today's agenda</h3><span class="lbl">${ag.source==='nudge'?'🌙 from last night’s nudge':'🗓️ from this week’s plan'} · ${now.toDateString()}</span></div>
    ${ag.rows.length?ag.rows.map((r,i)=>{const steps=r.how?howSteps(r.how):'',n=(steps.match(/class="agstep"/g)||[]).length||1,dn=(r.done||[]).filter(x=>x<n).length,all=dn>=n;
      return `<details class="agrow ${pcls(r.p)} ${all?'agdone':''}" data-key="${r.key}" data-n="${n}" ${/1/.test(r.p)&&i<3&&!all?'open':''}><summary><span class="pbadge ${pcls(r.p)}">${pemo(r.p)} ${esc(r.p.replace(/[*]/g,'')||'•')}</span><span class="agtime">🕒 ${mdi(r.time.replace(/[*]/g,''))}</span><span class="agplan">${mdi(r.plan)}</span><span class="agcount ${all?'ok':dn?'part':''}" title="Steps ticked">${all?'✅':dn?'🟡':'⬜'} ${dn}/${n}</span>${r.remark?'<span class="agrm" title="Has a remark">📝</span>':''}</summary>
        ${steps?`<ol class="aghow">${steps}</ol>`:`<ol class="aghow"><li class="agstep" data-si="0"><label class="agck"><input type="checkbox" data-si="0"><span class="agbox"></span></label><span class="agtxt">Done</span></li></ol>`}
        <div class="agfoot"><button class="ghost agall">${all?'↩️ Untick all':'✅ Mark all done'}</button><textarea class="agnote" rows="1" placeholder="📝 Remark — didn't do it? why? anything to remember…">${esc(r.remark||'')}</textarea></div></details>`;}).join(''):'<div class="lbl">No plan rows for today in 06 yet. The nightly nudge writes tomorrow’s plan there.</div>'}</div>`;
  m.innerHTML=`<div class="view">
   <div class="hero glass" data-go="focus" title="Open the focus timer"><div><div class="lbl">${now.toDateString()}</div><h1>${greet}, ${esc(S.name)}</h1>
     <div class="lbl">Study target today <b>${target}h</b> · focused so far <b>${fh.toFixed(2)}h</b></div></div>
     <div class="ringwrap">${ring(pct,'var(--ok)',104)}<div class="ringval big">${Math.round(pct*100)}<small>%</small></div></div></div>
   <div class="grid">${ms}
    <div class="glass card stat clickable" id="c-cards">${ic('cards','#5e5ce6',40)}<div><div class="lbl">Flashcards due</div><div class="strong xl">${d.cards_due}</div></div></div>
    <div class="glass card stat clickable" id="c-mist">${ic('target','#ff453a',40)}<div><div class="lbl">Open mistakes</div><div class="strong xl">${d.open_mistakes}</div></div></div>
    <div class="glass card stat" data-go="doc:04-90-Day-Plan.md" title="Open the plan">${ic('check','#30d158',40)}<div><div class="lbl">#1 hit this week</div><div class="strong xl">${ws.hit}/${ws.logged}</div></div></div>
    <div class="glass card stat" data-go="stats" title="Open Statistics">${ic('trend','#0a84ff',40)}<div><div class="lbl">Study logged this week</div><div class="strong xl">${ws.hours}h</div></div></div></div>
   ${agenda}
   <div class="two"><div>
     <div class="glass card" id="focusmini" data-go="focus"></div>
     <div class="glass card"><h3>Log today</h3>
      <div class="form" id="lform">
       <label>#1 done<select id="l1"><option>✓</option><option>✗</option></select></label>
       <label>Study h<input id="ls" type="number" step="0.25" min="0" value="${fh>0?fh.toFixed(2):''}" placeholder="${target}"></label>
       <label>Scroll min<input id="lsc" type="number" min="0" placeholder="20"></label>
       <label>Gym<select id="lg"><option>✓</option><option>✗</option><option>rest</option></select></label>
       <label class="wide">Quests<input id="lq" placeholder="eng✓ read✓ dsa✗"></label>
       <label class="wide">Note<input id="ln" placeholder="one honest line"></label></div>
      <div class="tpl" id="preview"></div>
      <div class="row"><button id="lsave">Save log</button><span class="lbl">Goes to the inbox → tonight's nudge files it into 06.</span></div></div>
    </div>
    <div class="glass card"><h3>${mdi(d.week_title||'This week')}</h3>
     ${d.week_log.map(l=>'<div class="logline"><span class="ltxt">'+mdi(l)+'</span></div>').join('')||'<div class="lbl">No entries yet.</div>'}
     ${d.inbox.length?'<h4>Pending — Claude files these tonight</h4>'+d.inbox.map((l,i)=>`<div class="logline pend"><span class="ltxt" id="it${i}">${esc(l)}</span><span class="acts"><button class="icon" data-ed="${i}" title="Edit">✏️</button><button class="icon" data-del="${i}" title="Delete">🗑️</button></span></div>`).join(''):''}
     ${d.quiz_results.length?'<h4>Recent quizzes</h4>'+d.quiz_results.map(l=>'<div class="logline"><span class="ltxt">'+esc(l)+'</span></div>').join(''):''}</div></div></div>`;
  renderMini();
  const line=()=>`#1 ${$('#l1').value} | study ${$('#ls').value||0}/${target}h | scroll ${$('#lsc').value||0}m | gym ${$('#lg').value} | quests: ${$('#lq').value||'-'} | ${$('#ln').value||''}`;
  const upd=()=>{$('#preview').textContent=line();};
  $('#lform').querySelectorAll('input,select').forEach(e=>{e.oninput=()=>{STATE.editing=true;upd();};e.onchange=e.oninput;});upd();
  $('#lsave').onclick=async()=>{await api('/api/log',{line:line()});STATE.editing=false;toast('✓ Logged — nice work');go('today',true);};
  $('#c-cards').onclick=()=>go('cards');$('#c-mist').onclick=()=>go('mistakes');wireAgenda(ag);cdTick();
  m.querySelectorAll('[data-del]').forEach(b=>b.onclick=async()=>{if(!confirm('Delete this pending log entry?'))return;await api('/api/inbox',{action:'delete',index:+b.dataset.del});toast('Deleted');go('today',true);});
  m.querySelectorAll('[data-ed]').forEach(b=>b.onclick=()=>{const i=+b.dataset.ed,sp=$('#it'+i),full=d.inbox[i],cut=full.indexOf('): '),body=cut>=0?full.slice(cut+3):full;
    STATE.editing=true;sp.innerHTML=`<input style="width:100%" value="${esc(body)}"><div class="lbl small">Enter to save · Esc to cancel</div>`;const inp=sp.querySelector('input');inp.focus();
    inp.onkeydown=async e=>{if(e.key==='Enter'){await api('/api/inbox',{action:'update',index:i,line:inp.value});STATE.editing=false;toast('Updated');go('today',true);}if(e.key==='Escape'){STATE.editing=false;go('today',true);}};});
}

/* ---------- flashcards ---------- */
async function vCards(m){
  const d=await api('/api/cards'),decks=[...new Set(d.cards.map(c=>c.deck))];
  const mem=STATE.cards||{};let deck=mem.deck&&(mem.deck==='all'||decks.includes(mem.deck))?mem.deck:'all',mode=mem.mode||'due',shuffle=!!mem.shuffle,queue=[],i=0,flipped=false;
  const remember=()=>{STATE.cards={deck,mode,shuffle,i};uiSave();};let firstBuild=true;
  const graded={};
  const shuf=a=>{a=a.slice();for(let k=a.length-1;k>0;k--){const j=Math.floor(Math.random()*(k+1));[a[k],a[j]]=[a[j],a[k]];}return a;};
  const head=()=>{const due=d.cards.filter(c=>c.due_now).length;
    const part=d.cards.filter(c=>graded[c.id]==='partial'||(!graded[c.id]&&c.last==='partial')).length;
    return `<h1 class="page">Flashcards</h1><div class="sub">${d.cards.length} cards · ${due} due · ✓ knew it → next box (1d, 3d, 7d, 14d) · 🟡 partly → same box, back tomorrow · ✗ missed → back to box 1</div>
    <div class="row between"><div class="seg" style="width:420px">${[['due','Due ('+due+')'],['all','All cards'],['partial','🟡 Partly ('+part+')'],['missed','Missed']].map(([k,l])=>`<button data-mode="${k}" class="${mode===k?'on':''}">${l}</button>`).join('')}</div>
     <button class="chip ${shuffle?'on':''}" id="shuf">Shuffle</button></div>
    <div class="row">${['all',...decks].map(x=>`<button class="chip ${x===deck?'on':''}" data-deck="${esc(x)}">${x==='all'?'All decks':esc(x)}</button>`).join('')}</div>`;};
  const hook=()=>{
    m.querySelectorAll('[data-deck]').forEach(b=>b.onclick=()=>{deck=b.dataset.deck;build();remember();});
    m.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>{mode=b.dataset.mode;build();remember();});
    const s=$('#shuf');if(s)s.onclick=()=>{shuffle=!shuffle;build();remember();};};
  const build=()=>{
    let q=d.cards.filter(c=>deck==='all'||c.deck===deck);
    if(mode==='due')q=q.filter(c=>c.due_now);
    if(mode==='missed')q=q.filter(c=>graded[c.id]==='miss'||(!graded[c.id]&&c.last==='miss')||(c.box===1&&!c.due_now&&c.last!=='partial'));
    if(mode==='partial')q=q.filter(c=>graded[c.id]==='partial'||(!graded[c.id]&&c.last==='partial'));
    queue=shuffle?shuf(q):q;i=0;
    if(firstBuild){firstBuild=false;if(mode!=='due'&&!shuffle&&mem.i>0&&mem.i<queue.length)i=mem.i;}  /* back where I left off (All / Partly / Missed) */
    draw();};
  const draw=()=>{
    if(!queue.length){STATE.editing=false;
      m.innerHTML='<div class="view">'+head()+`<div class="glass card center" style="padding:40px"><div style="font-size:52px">${mode==='due'?'🎉':'🗂️'}</div><h2>${mode==='due'?'All caught up':'Nothing here'}</h2><div class="lbl">${mode==='due'?'Switch to "All cards" to revisit anything, any time.':'Try another deck or mode.'}</div></div></div>`;hook();return;}
    if(i>=queue.length){STATE.editing=false;const done=Object.keys(graded).length;
      m.innerHTML='<div class="view">'+head()+`<div class="glass card center" style="padding:40px"><div style="font-size:52px">✅</div><h2>End of this set</h2><div class="lbl">${done} graded this session</div>
       <div class="row center"><button class="ghost" id="back1">‹ Go back</button><button id="again">↺ Start over</button></div></div></div>`;
      hook();$('#back1').onclick=()=>{i=queue.length-1;draw();};$('#again').onclick=()=>{i=0;draw();};if(mode==='due'&&done)confetti();return;}
    STATE.editing=true;const c=queue[i];flipped=false;const g=graded[c.id];if(!firstBuild){STATE.cards={deck,mode,shuffle,i};uiSave();}STATE.reportCtx={module:'Flashcards',ref:`${c.deck||''} · card ${i+1}`,text:(c.q||'')+(c.a?' → '+c.a:'')};
    m.innerHTML='<div class="view">'+head()+`<div class="bar" style="max-width:760px;margin:6px auto 0"><i style="width:${100*(i+1)/queue.length}%"></i></div>
     <div class="lbl center">${i+1} / ${queue.length} · ${esc(c.deck)} · box ${c.box}${g?` · <b style="color:${g==='knew'?'var(--ok)':g==='partial'?'#ffd60a':'var(--bad)'}">${g==='knew'?'✓ knew it':g==='partial'?'🟡 partly':'✗ missed'}</b>`:c.last==='partial'?' · <b style="color:#ffd60a">🟡 partly last time</b>':''}</div>
     <div class="flip" id="flip"><div class="flipin"><div class="face glass"><span class="tag">Question</span>${md(c.q)}</div><div class="face back glass"><span class="tag">Answer</span>${md(c.a)}</div></div></div>
     <div class="row center"><button class="ghost" id="prev" ${i===0?'disabled':''}>‹ Prev</button><span id="btns"><button class="ghost" id="show">Flip <span class="lbl">(space)</span></button></span><button class="ghost" id="next">Next ›</button></div>
     <div class="lbl center small">← → to move · space to flip · 1 missed · 2 knew it · 3 partly · moving on without grading keeps the card's schedule unchanged</div></div>`;
    hook();
    const grade=async r=>{await api('/api/card',{id:c.id,result:r});graded[c.id]=r;c.due_now=false;i++;draw();};
    const flip=()=>{flipped=!flipped;$('#flip').classList.toggle('on',flipped);
      $('#btns').innerHTML=flipped?'<button class="bad" id="miss">✗ Missed (1)</button> <button class="partbtn" id="part">🟡 Partly (3)</button> <button class="ok" id="knew">✓ Knew it (2)</button> <button class="ghost" id="unflip">Flip back</button>':'<button class="ghost" id="show">Flip <span class="lbl">(space)</span></button>';
      if(flipped){$('#miss').onclick=()=>grade('miss');$('#part').onclick=()=>grade('partial');$('#knew').onclick=()=>grade('knew');$('#unflip').onclick=flip;}else $('#show').onclick=flip;};
    $('#show').onclick=flip;$('#flip').onclick=flip;
    $('#prev').onclick=()=>{if(i>0){i--;draw();}};$('#next').onclick=()=>{i++;draw();};
    document.onkeydown=e=>{if(STATE.view!=='cards')return globalKeys(e);
      if(e.code==='Space'){e.preventDefault();flip();}
      else if(e.key==='ArrowLeft'){if(i>0){i--;draw();}}
      else if(e.key==='ArrowRight'){i++;draw();}
      else if(flipped&&e.key==='1')grade('miss');else if(flipped&&e.key==='2')grade('knew');else if(flipped&&e.key==='3')grade('partial');else globalKeys(e);};
  };
  build();
}

/* ---------- quiz ---------- */
async function vQuiz(m){
  const list=await api('/api/quizzes');
  /* status (Dec 1, his ask): 🆕 not attempted · 🔴 last < 70% · 🟡 70–84% · ✅ 85%+ — low/unattempted first */
  const st=q=>q.attempts?(q.last<70?'low':q.last<85?'mid':'good'):'new';
  const rank={new:0,low:1,mid:2,good:3};
  STATE.qf=STATE.qf||'focus';
  /* level 1: course (AZ-700, AZ-400, CKA…) — from the file name; level 2: status */
  const course=q=>{const b=q.rel.split('/').pop().replace(/\.md$/,'').replace(/^wrong-/,'').replace(/-set\d+$/,'');return b.toUpperCase();};
  const courses=[...new Set(list.map(course))].sort((a,b)=>/700/.test(b)-/700/.test(a)||a.localeCompare(b));
  if(!STATE.qc||(STATE.qc!=='all'&&!courses.includes(STATE.qc)))STATE.qc=courses.find(c=>/AZ-700/.test(c))||'all';
  const inC=list.filter(q=>STATE.qc==='all'||course(q)===STATE.qc);
  const cnt=k=>inC.filter(q=>st(q)===k).length;
  let show=list.map((q,k)=>({q,k})).filter(x=>STATE.qc==='all'||course(x.q)===STATE.qc);
  if(STATE.qf==='focus')show.sort((a,b)=>(a.q.rel.includes('wrong-')?-1:0)-(b.q.rel.includes('wrong-')?-1:0)||rank[st(a.q)]-rank[st(b.q)]||(a.q.last??-1)-(b.q.last??-1));
  else if(STATE.qf!=='all')show=show.filter(x=>st(x.q)===STATE.qf);
  const badge=q=>{const s=st(q);return s==='new'?'<span class="qbadge qb-new">🆕 Not attempted</span>':`<span class="qbadge qb-${s}">${s==='low'?'🔴':s==='mid'?'🟡':'✅'} Last ${q.last}%</span>`;};
  m.innerHTML=`<div class="view"><h1 class="page">Quiz</h1><div class="sub">Scores go to the Sunday review. Every missed question becomes a flashcard automatically.</div>
   <div class="row" style="margin:0 0 8px"><label class="swrow" title="Each quiz gets a time limit from its questions' difficulty (easy ~45 s · medium ~75 s · hard ~2 min per question). The clock can't be paused; when it runs out, unanswered questions count as missed."><input type="checkbox" role="switch" id="qtim" ${STATE.qtimer?'checked':''} aria-checked="${!!STATE.qtimer}"><span>⏱ Timed mode (exam practice)</span><span class="swstate">${STATE.qtimer?'ON':'OFF'}</span></label></div>
   <div class="row qcourses">${['all',...courses].map(c=>`<button class="chip ${STATE.qc===c?'on':''}" data-qc="${esc(c)}">${c==='all'?'📚 All courses':'🎓 '+esc(c)} <span class="lbl">${c==='all'?list.length:list.filter(q=>course(q)===c).length}</span></button>`).join('')}</div>
   <div class="doctools"><div class="seg">${[['focus','🎯 Focus first'],['new',`🆕 New (${cnt('new')})`],['low',`🔴 Below 70% (${cnt('low')})`],['mid',`🟡 70–84% (${cnt('mid')})`],['good',`✅ 85%+ (${cnt('good')})`],['all','📋 All']].map(([k,l])=>`<button data-qf="${k}" class="${STATE.qf===k?'on':''}">${l}</button>`).join('')}</div></div>
   <div class="grid">${show.map(({q,k})=>`<div class="glass card clickable qcard qs-${st(q)}" data-k="${k}">
     <div class="row between" style="margin:0 0 10px">${ic('quiz','#bf5af2',40)}${badge(q)}</div>
     <h3>${esc(q.title)}</h3>
     <div class="lbl">${q.count} questions${STATE.qtimer&&q.limit?` · ⏱ ${Math.round(q.limit/60)} min`:''}${q.attempts?` · 🔁 ${q.attempts} attempt${q.attempts>1?'s':''} · 🏆 best ${q.best}% · 📅 ${esc(q.last_when.slice(0,10))}`:''}</div>
     <div class="qgo">${q.attempts?'🔁 Retry':'▶️ Start'}</div></div>`).join('')||'<div class="lbl">Nothing in this filter. 🎉</div>'}</div></div>`;
  m.querySelectorAll('[data-qf]').forEach(b=>b.onclick=()=>{STATE.qf=b.dataset.qf;uiSave();vQuiz(m);});
  m.querySelectorAll('[data-qc]').forEach(b=>b.onclick=()=>{STATE.qc=b.dataset.qc;uiSave();vQuiz(m);});
  $('#qtim').onchange=e=>{STATE.qtimer=e.target.checked;uiSave();toast(STATE.qtimer?'⏱ Timed mode on — the clock can’t be paused':'⏱ Timed mode off');vQuiz(m);};
  m.querySelectorAll('[data-k]').forEach(el=>el.onclick=()=>runQuiz(m,list[+el.dataset.k].rel));
}
/* ⏱ seconds per question from its difficulty: an explicit (easy)/(medium)/(hard) tag wins, else length, options and multi-answer */
function qSeconds(q){const t=(q.q||'')+' '+(q.opts||[]).map(o=>o.t).join(' ');const tag=(q.q||'').match(/\((easy|medium|hard)\)/i);
  if(tag)return {easy:45,medium:75,hard:120}[tag[1].toLowerCase()];
  const words=t.split(/\s+/).length,multi=(q.opts||[]).filter(o=>o.ok).length>1;
  return Math.max(40,Math.min(150,Math.round(30+words*0.9+(multi?25:0)+((q.opts||[]).length>4?10:0))));}
const qLevel=sec=>sec<60?'🟢 Easy':sec<90?'🟡 Medium':'🔴 Hard';
async function runQuiz(m,rel){
  /* one question at a time with instant feedback; ← Previous to look back, 🤷 Don't know = counted as missed (it is a gap), answer shown */
  const qz=await api('/api/quiz?path='+encodeURIComponent(rel));let i=0;const ans=[];STATE.editing=true;
  const timed=!!STATE.qtimer,limit=qz.questions.reduce((a,q)=>a+qSeconds(q),0),t0=Date.now();let tH=null,timeout=false;
  const left=()=>Math.max(0,Math.round(limit-(Date.now()-t0)/1000)),fmtS=x=>`${Math.floor(x/60)}:${String(x%60).padStart(2,'0')}`;
  if(timed){clearInterval(STATE.qTimerH);STATE.qTimerH=tH=setInterval(()=>{const el=$('#qclock');if(!document.body.contains(el)&&STATE.view!=='quiz'){/* left the page: the clock keeps running */}
      const L=left();if(el){el.textContent='⏱ '+fmtS(L);el.classList.toggle('hot',L<=60);}
      if(L<=0){clearInterval(tH);timeout=true;qz.questions.forEach((_,j)=>{if(ans[j]===undefined)ans[j]='skip';});i=qz.questions.length;if(STATE.view==='quiz')draw();toast('⏱ Time is up — unanswered questions count as missed','err');}},500);}
  const finish=()=>{const n=qz.questions.length;let score=0;const missed=[];
    qz.questions.forEach((q,j)=>{const a=ans[j];if(a!==undefined&&a!=='skip'&&q.opts[a].ok)score++;
      else missed.push({q:q.q,a:q.opts.filter(o=>o.ok).map(o=>o.t).join(' / ')+(q.exp?'\n\n'+q.exp:''),opts:q.opts,exp:q.exp});});
    STATE.editing=false;if(tH)clearInterval(tH);const used=Math.min(limit,Math.round((Date.now()-t0)/1000));const pct=n?score/n:0,skipped=ans.filter(a=>a==='skip').length;
    m.innerHTML=`<div class="view"><h1 class="page">${esc(qz.title)}</h1><div class="glass card center" style="padding:30px"><div class="ringwrap">${ring(pct,pct>=.8?'var(--ok)':pct>=.6?'var(--warn)':'var(--bad)',140)}<div class="ringval big">${score}/${n}</div></div>
     <h2>${pct>=.8?'Exam-ready on this set 🔥':pct>=.6?'Close — review the misses':'Good data — the misses are now flashcards'}</h2>${skipped?`<div class="lbl">🤷 ${skipped} marked "don't know" — counted as missed, so they come back</div>`:''}</div>
     ${missed.length?'<div class="glass card"><h3>Missed → added to flashcards</h3>'+missed.map(x=>'<div class="logline"><span class="ltxt">'+mdi(x.q)+'</span></div>').join('')+'</div>':''}
     <div class="row"><button id="again" class="ghost">↺ Retry</button><button id="back">Back to quizzes</button></div></div>`;
    api('/api/quiz-result',{quiz:rel,score,total:n,missed,timed,used,limit,timeout});if(pct>=.8)confetti();
    if(timed)$('.view .card.center').insertAdjacentHTML('beforeend',`<div class="lbl">⏱ ${timeout?'Time ran out':'Finished in '+fmtS(used)} · limit ${fmtS(limit)}</div>`);
    $('#back').onclick=()=>go('quiz');$('#again').onclick=()=>runQuiz(m,rel);};
  const draw=()=>{
    const n=qz.questions.length;if(i>=n)return finish();
    STATE.reportCtx={module:'Quiz',ref:`${rel.split('/').pop()} · Q${i+1}`,text:(qz.questions[i]||{}).q||''};
    const q=qz.questions[i],a=ans[i],done=a!==undefined,score=ans.filter((x,j)=>x!==undefined&&x!=='skip'&&qz.questions[j].opts[x].ok).length,left=n-ans.filter(x=>x!==undefined).length;
    m.innerHTML=`<div class="view"><h1 class="page">${esc(qz.title)}</h1><div class="sub">Question ${i+1} of ${n} · score ${score} · ${left} left · ${qLevel(qSeconds(q))}${timed?` <span class="qclock" id="qclock" title="Timed quiz: can't be paused">⏱ ${fmtS(Math.max(0,Math.round(limit-(Date.now()-t0)/1000)))}</span>`:''}</div><div class="bar"><i style="width:${100*(n-left)/n}%"></i></div>
     <div class="qdots">${qz.questions.map((_,j)=>{const x=ans[j];const c=x===undefined?'':x==='skip'?'skip':qz.questions[j].opts[x].ok?'ok':'bad';return `<button class="qdot ${c} ${j===i?'cur':''}" data-j="${j}" title="Question ${j+1}">${j+1}</button>`;}).join('')}</div>
     <div class="glass card"><div style="font-size:16.5px;line-height:1.6">${md(q.q)}</div><div class="opts">${q.opts.map((o,k)=>`<button class="opt" data-k="${k}"><b>${'ABCDEFG'[k]}.</b> ${mdi(o.t)}</button>`).join('')}</div><div id="exp"></div>
     <div class="row qnav"><button class="ghost" id="prev" ${i===0?'disabled':''}>← Previous</button>${done?'':'<button class="ghost" id="skip" title="Counts as missed and shows the answer">🤷 Don\'t know</button>'}<button id="next" ${done?'':'class="ghost"'}>${i+1<n?(done?'Next →':'Skip for now →'):(left>(done?0:1)?'Finish anyway':'See score')}</button></div></div></div>`;
    const reveal=k=>{m.querySelectorAll('.opt').forEach((x,j)=>{x.disabled=true;if(q.opts[j].ok)x.classList.add('right');else if(j===k)x.classList.add('wrong');});
      $('#exp').innerHTML=(k==='skip'?'<div class="exp">🤷 Marked as don\'t know — the right answer is in green.</div>':'')+(q.exp?'<div class="exp">💡 '+mdi(q.exp)+'</div>':'');};
    if(done)reveal(a);
    const pick=k=>{if(ans[i]!==undefined)return;ans[i]=k;draw();};
    m.querySelectorAll('.opt').forEach(b=>b.onclick=()=>pick(+b.dataset.k));
    m.querySelectorAll('.qdot').forEach(b=>b.onclick=()=>{i=+b.dataset.j;draw();});
    $('#prev').onclick=()=>{if(i>0){i--;draw();}};
    if($('#skip'))$('#skip').onclick=()=>pick('skip');
    $('#next').onclick=()=>{const nxt=ans.findIndex((x,j)=>j>i&&x===undefined);
      if(i+1<n&&ans[i]!==undefined&&nxt<0&&ans.filter(x=>x!==undefined).length<n){const first=ans.findIndex(x=>x===undefined);i=first<0?i+1:first;}
      else if(i+1<n)i++;else{const first=[...Array(n).keys()].find(j=>ans[j]===undefined);if(first!==undefined&&!confirm(`${left} question(s) not answered — they count as missed. Finish anyway?`)){i=first;}else{qz.questions.forEach((_,j)=>{if(ans[j]===undefined)ans[j]='skip';});i=n;}}draw();};
    document.onkeydown=e=>{const k='abcdefg'.indexOf(e.key.toLowerCase());if(k>=0&&k<q.opts.length)pick(k);else if(e.key==='Enter'||e.key==='ArrowRight')$('#next').click();else if(e.key==='ArrowLeft')$('#prev').click();else if(e.key==='?')$('#skip')&&$('#skip').click();else globalKeys(e);};
  };
  draw();
}

/* ---------- labs ---------- */
async function vLabs(m){
  const d=await api('/api/labs');
  m.innerHTML=`<div class="view"><h1 class="page">Labs</h1><div class="sub">Pick a lab → deploy on killercoda → fill FINDINGS as you go → tell Claude "lab done".</div>
   <div class="row"><button class="ghost" id="guide">Guide</button><button class="ghost" id="scoring">Scoring</button></div>`+
   d.tracks.map((t,ti)=>`<div class="track">${esc(t.track)}</div><div class="grid">${t.labs.map((l,li)=>`<div class="glass card clickable" data-t="${ti}" data-l="${li}"><div style="margin-bottom:10px">${ic('labs','#32ade6',40)}</div><h3>${esc(l.name)}</h3><div class="lbl">${l.findings?'worksheet lab':'quick drill'}</div></div>`).join('')}</div>`).join('')+'</div>';
  m.querySelectorAll('[data-t]').forEach(el=>el.onclick=()=>openLab(m,d.tracks[+el.dataset.t].labs[+el.dataset.l]));
  $('#guide').onclick=()=>vDoc(m,'labs/GUIDE.md','Lab guide');$('#scoring').onclick=()=>vDoc(m,'labs/SCORING.md','Scoring');
}
async function openLab(m,l){
  STATE.editing=true;
  let html='<div class="view"><div class="row"><button class="ghost" id="back">← All labs</button></div><div class="glass card doc">'+md(await api('/api/file?path='+encodeURIComponent(l.readme)))+'</div>';
  for(const f of l.files){const body=await api('/api/file?path='+encodeURIComponent(f));
    html+=`<div class="glass card"><div class="row between" style="margin-top:0"><b>${esc(f.split('/').pop())}</b><button class="ghost copy">Copy</button></div><pre class="code">${esc(body)}</pre></div>`;}
  if(l.findings){const fv=await api('/api/file?path='+encodeURIComponent(l.findings));
    html+=`<div class="glass card"><h3>FINDINGS — fill as you go, not after</h3><textarea id="fnd">${esc(fv)}</textarea><div class="row"><button id="fsave">Save FINDINGS <span class="lbl">(Ctrl+S)</span></button></div></div>`;}
  m.innerHTML=html+'</div>';links(m);
  $('#back').onclick=()=>go('labs');
  m.querySelectorAll('.copy').forEach(b=>b.onclick=()=>{navigator.clipboard.writeText(b.closest('.card').querySelector('pre').textContent);b.textContent='Copied';toast('Copied — paste it into killercoda');});
  if(l.findings){const save=async()=>{await api('/api/save',{path:l.findings,content:$('#fnd').value});toast('✓ FINDINGS saved');};$('#fsave').onclick=save;
    document.onkeydown=e=>{if(e.ctrlKey&&e.key==='s'){e.preventDefault();save();}else globalKeys(e);};}
}

/* ---------- notes ---------- */
async function vNotes(m){
  const list=await api('/api/notes');
  const nemo=n=>/az-700/i.test(n)?'🌐':/az-400/i.test(n)?'🚀':/cka|k8s/i.test(n)?'☸️':/score/i.test(n)?'📈':/recall/i.test(n)?'🧠':'📝';
  STATE.note=STATE.note&&list.includes(STATE.note)?STATE.note:(list.find(n=>/az-700/i.test(n))||list[0]);
  m.innerHTML=`<div class="view"><h1 class="page">Notes</h1><div class="sub">💡 After every video: Point | Artifact | Use. Start a line with <b>?</b> for a gap — it shows up below as ❓ and becomes a flashcard.</div>
   <div class="row">${list.map(n=>`<button class="chip nb" data-p="${esc(n)}">${nemo(n)} ${esc(n.replace('notes/','').replace(/\.md$/,''))}</button>`).join('')}</div><div id="ned"></div></div>`;
  m.querySelectorAll('.nb').forEach(b=>b.onclick=()=>{STATE.note=b.dataset.p;uiSave();readNote(b.dataset.p);});
  if(list.length)readNote(STATE.note);
}
async function readNote(p){
  STATE.editing=false;document.querySelectorAll('.nb').forEach(b=>b.classList.toggle('on',b.dataset.p===p));
  const t=await api('/api/file?path='+encodeURIComponent(p));
  const gaps=[...t.matchAll(/^\s*(?:[-*]\s*)?\?\s*(.+)$/gm)].map(x=>x[1].trim()).filter(Boolean);
  const words=t.split(/\s+/).filter(Boolean).length;
  $('#ned').innerHTML=`<div class="doctools"><span class="pill glass">📄 ${esc(p.replace('notes/',''))}</span><span class="lbl">🧾 ${words} words · ❓ ${gaps.length} gaps</span>
     <button id="nedit">✏️ Edit</button></div>
   ${gaps.length?`<details class="glass card sec gapbox" ${gaps.length<=8?'open':''}><summary><span class="sectitle">❓ Your gaps to master (${gaps.length})</span><span class="secmeta">tap a gap to find it</span></summary><div class="gaplist">${gaps.map((g,i)=>`<button class="gapchip" data-g="${i}">❓ ${mdi(g.length>110?g.slice(0,108)+'…':g)}</button>`).join('')}</div></details>`:''}
   <div id="nread"></div>`;
  richDoc($('#nread'),t,p,p.replace('notes/','').replace(/\.md$/,''));
  $('#nedit').onclick=()=>editNote(p);
  $('#ned').querySelectorAll('[data-g]').forEach(b=>b.onclick=()=>{const q=$('#nread .docsearch');q.value=gaps[+b.dataset.g].replace(/[*_`]/g,'').slice(0,40);q.oninput();
    const hit=[...$('#nread').querySelectorAll('.doc li,.doc p,.doc td')].find(e=>e.textContent.includes(q.value.slice(0,25)));if(hit){hit.classList.add('flash');hit.scrollIntoView({behavior:'smooth',block:'center'});setTimeout(()=>hit.classList.remove('flash'),2200);}});
}
async function editNote(p){
  STATE.editing=true;document.querySelectorAll('.nb').forEach(b=>b.classList.toggle('on',b.dataset.p===p));
  const t=await api('/api/file?path='+encodeURIComponent(p));
  $('#ned').innerHTML=`<div class="two"><div class="glass card"><div class="row between" style="margin-top:0"><b>✏️ ${esc(p)}</b><span><button id="nsave">💾 Save <span class="lbl">(Ctrl+S)</span></button> <button class="ghost" id="nread2">📖 Done</button></span></div><textarea id="ntxt" class="tall">${esc(t)}</textarea></div><div class="glass card doc" id="nprev">${md(t)}</div></div>`;
  $('#nread2').onclick=async()=>{await api('/api/save',{path:p,content:$('#ntxt').value});toast('✓ Note saved');document.onkeydown=globalKeys;readNote(p);};
  const save=async()=>{await api('/api/save',{path:p,content:$('#ntxt').value});toast('✓ Note saved');};
  $('#ntxt').oninput=()=>{$('#nprev').innerHTML=md($('#ntxt').value);};
  $('#nsave').onclick=save;
  document.onkeydown=e=>{if(e.ctrlKey&&e.key==='s'){e.preventDefault();save();}else globalKeys(e);};
}

/* ---------- settings ---------- */
async function vSettings(m){
  STATE.editing=true;const s=JSON.parse(JSON.stringify(S));
  const PAL=[['#0a84ff','#0a84ff'],['#bf5af2','#bf5af2'],['#ff375f','#ff375f'],['#ff453a','#ff453a'],['#ff9f0a','#ff9f0a'],['#ffd60a','#ffd60a'],['#30d158','#30d158'],['#8e8e93','#8e8e93']];
  const daysOpt=v=>['daily','weekdays','weekends','mon','tue','wed','thu','fri','sat','sun'].concat(['daily','weekdays','weekends','mon','tue','wed','thu','fri','sat','sun'].includes(v)?[]:[v]).map(o=>`<option ${o===v?'selected':''}>${esc(o)}</option>`).join('');
  const draw=()=>{
    m.innerHTML=`<div class="view"><h1 class="page">Settings</h1><div class="sub">Everything here lives in <code>Dream App/config/settings.json</code> — Claude reads it too.</div>
     <div class="two"><div>
      <div class="glass card"><h3>Profile</h3><div class="form"><label class="full">Display name<input id="s-name" value="${esc(s.name)}"></label></div></div>
      <div class="glass card"><h3>Appearance</h3>
       <div class="seg" id="s-theme" style="max-width:340px">${['light','dark','system'].map(t=>`<button data-t="${t}" class="${s.theme===t?'on':''}">${t==='light'?'Light':t==='dark'?'Dark':'Auto'}</button>`).join('')}</div>
       <div class="row" style="margin-top:14px"><span class="lbl">Accent</span><input type="color" id="s-a1" value="${s.accent}"><input type="color" id="s-a2" value="${s.accent2}">
        <div class="palette">${PAL.map((p,i)=>`<div class="sw" data-pal="${i}" style="background:linear-gradient(135deg,${p[0]},${p[1]})"></div>`).join('')}</div></div></div>
      <div class="glass card"><h3>Sync &amp; notifications</h3><div class="form">
       <label>Sync every (s)<input id="s-ref" type="number" min="5" max="300" value="${s.refresh_seconds}"></label>
       <label class="wide">Desktop notifications<select id="s-not"><option value="1" ${s.notifications?'selected':''}>On</option><option value="0" ${!s.notifications?'selected':''}>Off</option></select></label>
       <label>&nbsp;<button class="ghost" id="s-perm" type="button">Allow</button></label></div>
       <div class="lbl small">Each sync checks for file changes and your schedule, and alerts you when a routine block or reminder starts.</div></div>
      <div class="glass card"><h3>🔒 Privacy</h3>
       <label class="swrow"><input type="checkbox" role="switch" id="s-priv" ${STATE.reveal?'':'checked'}><span>🙈 Hide money &amp; personal figures (₹ amounts, LPA, salary, Money page numbers, <code class="nopriv">[[private: …]]</code> text)</span></label>
       <div class="lbl small">Always hidden again when the app starts. Alt+click a hidden value to peek at just that one.</div></div>
      <div class="glass card"><h3>🔄 App</h3><div class="row" style="margin:0;align-items:center"><span class="lbl">Version <b id="s-ver">…</b></span><span style="flex:1"></span>
       <button class="ghost" id="s-restart" title="Restart the app server and reload — loads the latest version; you stay signed in">🔄 Restart app</button></div>
       <div class="lbl small">When a new version is ready, a banner offers the restart automatically.</div></div>
      <div class="glass card"><h3>🖥️ App &amp; bubble</h3>
       <label class="swrow"><input type="checkbox" role="switch" id="s-win" ${(s.app||{}).start_with_windows!==false?'checked':''}><span>🪟 Start the background service when Windows starts (no window — just keeps the app ready)</span></label>
       <label class="swrow"><input type="checkbox" role="switch" id="s-bub" ${(s.app||{}).bubble_autostart!==false?'checked':''}><span>🫧 Start the desktop bubble with the app</span></label>
       <label class="swrow"><input type="checkbox" role="switch" id="s-bot" ${(s.app||{}).bot!==false?'checked':''}><span>🤖 Assistant bubble (uses Claude Code on this PC and your Claude plan's usage)</span></label>
       <label class="swrow"><span>🧠 Assistant model</span><select id="s-botm">${[['default','Claude Code default'],['haiku','Haiku · fastest'],['sonnet','Sonnet · balanced'],['opus','Opus · strongest']].map(([v,l])=>`<option value="${v}" ${((s.app||{}).bot_model||'default')===v?'selected':''}>${l}</option>`).join('')}</select></label>
       <label class="swrow"><input type="checkbox" role="switch" id="s-mini" ${(s.app||{}).mini_timer?'checked':''}><span>⏱️ Floating mini timer inside the app (on pages other than Focus, when the desktop bubble is off)</span></label>
       <div class="lbl" style="margin:10px 0 6px">⏰ Countdown alerts in a focus session (minutes left)</div>
       <div class="row" style="margin:0;gap:8px">${[30,20,15,10,5,3,2,1].map(n=>`<label class="chipck"><input type="checkbox" data-al="${n}" ${((s.app||{}).alerts_focus||[10,5,1]).includes(n)?'checked':''}><span>${n} min</span></label>`).join('')}</div>
       <label class="swrow"><input type="checkbox" role="switch" id="s-albr" ${(s.app||{}).alert_break!==false?'checked':''}><span>☕ Alert 1 minute before a break ends</span></label>
       <label class="swrow"><input type="checkbox" role="switch" id="s-alsnd" ${(s.app||{}).alert_sound!==false?'checked':''}><span>🔊 Play a 2-second chime with each alert</span></label>
       <div class="lbl small" style="margin-top:8px">Notifications only come while the app is open (minimised counts). The bubble closes a few seconds after you close the app.</div></div>
      <div class="glass card"><h3>Study targets (hours)</h3><div class="form">
       <label>Weekday<input id="s-tw" type="number" step="0.25" value="${s.targets.weekday}"></label><label>Saturday<input id="s-ts" type="number" step="0.25" value="${s.targets.sat}"></label>
       <label>Sunday<input id="s-tu" type="number" step="0.25" value="${s.targets.sun}"></label><label>Timer sound<select id="s-snd"><option value="1" ${s.timer.sound?'selected':''}>On</option><option value="0" ${!s.timer.sound?'selected':''}>Off</option></select></label></div></div>
     </div><div>
      <div class="glass card"><h3>Milestones</h3><div id="s-ms">${s.milestones.map((x,i)=>`<div class="mrow"><input data-ml="${i}" value="${esc(x.label)}" placeholder="Label"><input type="date" data-md="${i}" value="${x.date}"><input type="time" data-mt="${i}" value="${esc(x.time||'')}" title="Start time (optional). The live countdown runs to this time; empty = midnight"><button class="icon" data-mx="${i}" title="Remove">🗑️</button></div>`).join('')}</div>
       <button class="ghost" id="s-madd">＋ Add milestone</button></div>
      <div class="glass card"><h3>Reminders</h3><div class="lbl small" style="margin-bottom:10px">Your weekday routine blocks come from 03-Daily-Routine.md automatically; add extra reminders here.</div>
       <div id="s-rm">${s.reminders.map((x,i)=>`<div class="rrow"><input data-rl="${i}" value="${esc(x.label)}" placeholder="Label"><input type="time" data-rt="${i}" value="${x.time}"><select data-rd="${i}">${daysOpt(x.days)}</select><button class="icon" data-rx="${i}" title="Remove">🗑️</button></div>`).join('')}</div>
       <button class="ghost" id="s-radd">＋ Add reminder</button></div>
      <div class="glass card"><h3>Security</h3><div class="form">
       <label class="full">Current password<input type="password" id="s-po" autocomplete="current-password"></label>
       <label class="wide">New password<input type="password" id="s-pn" autocomplete="new-password"></label><label class="wide">Confirm new<input type="password" id="s-pc" autocomplete="new-password"></label></div>
       <div class="row"><button class="ghost" id="s-pw">Change password</button></div></div>
      <div class="glass card"><h3>👆 Fingerprint sign-in</h3><div class="lbl small" style="margin-bottom:10px">Uses Windows Hello (the same fingerprint as your Windows login). Your password still works as a backup. Only a public key is saved, in <code>config/webauthn.json</code> — never in Git.</div>
       <div id="s-fpl" class="lbl small" style="margin-bottom:8px">Checking…</div>
       <div class="form"><label class="full">Confirm with your password<input type="password" id="s-fpw" autocomplete="current-password"></label></div>
       <div class="row"><button id="s-fpadd">👆 Set up fingerprint</button><button class="ghost" id="s-fprm" hidden>🗑️ Remove</button></div></div>
     </div></div>
     <div class="savebar"><button id="s-save">Save</button><button class="ghost" id="s-cancel">Discard changes</button></div></div>`;
    const live=()=>applyTheme(s);
    $('#s-priv').onchange=e=>{setReveal(!e.target.checked);toast(e.target.checked?'🙈 Personal figures hidden':'👁 Personal figures shown — hidden again on the next start');};
    $('#s-restart').onclick=()=>restartApp();
    api('/api/version').then(v=>{const el=$('#s-ver');if(el)el.textContent=v.version||'?';}).catch(()=>{});
    m.querySelectorAll('#s-theme button').forEach(b=>b.onclick=()=>{s.theme=b.dataset.t;draw();live();});
    $('#s-a1').oninput=e=>{s.accent=e.target.value;live();};$('#s-a2').oninput=e=>{s.accent2=e.target.value;live();};
    m.querySelectorAll('[data-pal]').forEach(el=>el.onclick=()=>{[s.accent,s.accent2]=PAL[+el.dataset.pal];draw();live();});
    $('#s-perm').onclick=async()=>{if(!('Notification' in window))return toast('Notifications not supported here','err');const p=await Notification.requestPermission();toast(p==='granted'?'✓ Desktop notifications enabled':'Notifications blocked — allow them in the browser settings',p==='granted'?'':'err');};
    const collect=()=>{s.name=$('#s-name').value;s.refresh_seconds=+$('#s-ref').value;s.notifications=$('#s-not').value==='1';
      s.targets={weekday:+$('#s-tw').value,sat:+$('#s-ts').value,sun:+$('#s-tu').value};s.timer.sound=$('#s-snd').value==='1';
      s.app={start_with_windows:$('#s-win').checked,bubble_autostart:$('#s-bub').checked,mini_timer:$('#s-mini').checked,bot:$('#s-bot').checked,bot_model:$('#s-botm').value,alerts_focus:[...m.querySelectorAll('[data-al]')].filter(x=>x.checked).map(x=>+x.dataset.al),alert_break:$('#s-albr').checked,alert_sound:$('#s-alsnd').checked};
      s.milestones=s.milestones.map((x,i)=>({label:m.querySelector(`[data-ml="${i}"]`).value,date:m.querySelector(`[data-md="${i}"]`).value,time:m.querySelector(`[data-mt="${i}"]`).value}));
      s.reminders=s.reminders.map((x,i)=>({label:m.querySelector(`[data-rl="${i}"]`).value,time:m.querySelector(`[data-rt="${i}"]`).value,days:m.querySelector(`[data-rd="${i}"]`).value}));};
    $('#s-madd').onclick=()=>{collect();s.milestones.push({label:'',date:new Date().toISOString().slice(0,10)});draw();};
    $('#s-radd').onclick=()=>{collect();s.reminders.push({label:'',time:'09:00',days:'daily'});draw();};
    m.querySelectorAll('[data-mx]').forEach(b=>b.onclick=()=>{collect();s.milestones.splice(+b.dataset.mx,1);draw();});
    m.querySelectorAll('[data-rx]').forEach(b=>b.onclick=()=>{collect();s.reminders.splice(+b.dataset.rx,1);draw();});
    $('#s-save').onclick=async()=>{collect();try{const prev=S.refresh_seconds;S=await api('/api/settings',s);applyTheme();toast('✓ Settings saved');STATE.editing=false;if(S.refresh_seconds!==prev)startLoops();go('settings');}catch(e){toast(e.message,'err');}};
    $('#s-cancel').onclick=()=>{applyTheme();go('settings');};
    $('#s-pw').onclick=async()=>{const o=$('#s-po').value,n=$('#s-pn').value;if(n.length<8)return toast('New password: at least 8 characters','err');if(n!==$('#s-pc').value)return toast('New passwords do not match','err');
      try{await api('/api/password',{old:o,new:n});toast('✓ Password changed');['#s-po','#s-pn','#s-pc'].forEach(x=>$(x).value='');}catch(e){toast(e.message,'err');}};
    const fpList=async()=>{try{const r=await api('/api/webauthn/list',{});const l=$('#s-fpl');if(!l)return;
      l.innerHTML=r.creds.length?r.creds.map(c=>`✅ ${esc(c.label)} · added ${esc(c.added)}`).join('<br>'):(fpReady()?'❌ Not set up yet':'⚠️ Open the app at http://localhost:8788 to use the fingerprint');
      $('#s-fprm').hidden=!r.creds.length;$('#s-fpadd').textContent=r.creds.length?'👆 Set up again':'👆 Set up fingerprint';}catch(e){}};
    fpList();
    $('#s-fpadd').onclick=async()=>{try{await fingerprintSetup($('#s-fpw').value);$('#s-fpw').value='';toast('✅ Fingerprint saved — use it on the lock screen');fpList();}catch(e){toast(e.message,'err');}};
    $('#s-fprm').onclick=async()=>{if(!confirm('Remove fingerprint sign-in? Your password keeps working.'))return;await api('/api/webauthn/remove',{});toast('Fingerprint sign-in removed');fpList();};
  };
  draw();
}
boot();
</script></body></html>"""


def stop_widget():
    """Stop any running desktop bubble (old or invisible ones too) so a fresh copy can start."""
    import subprocess
    if os.name != "nt":
        return
    ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
          "Where-Object { $_.CommandLine -like '*timer_widget.pyw*' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, timeout=15, creationflags=0x08000000)  # CREATE_NO_WINDOW
    except Exception:
        pass


class AppServer(http.server.ThreadingHTTPServer):
    """On Windows SO_REUSEADDR lets two servers listen on the same port at once (requests then hit the old one).
    Use SO_EXCLUSIVEADDRUSE instead, so a second copy fails to start and the old one must be stopped first."""
    allow_reuse_address = os.name != "nt"
    request_queue_size = 128   # default 5 → connections were reset under bursts
    daemon_threads = True

    def server_bind(self):
        import socket
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def stop_other_servers():
    """Windows: stop any other running copy of this app server (old versions that still hold the port)."""
    import subprocess
    if os.name != "nt":
        return
    ps = (f"Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
          f"Where-Object {{ $_.CommandLine -like '*dreamapp.py*' -and $_.ProcessId -ne {os.getpid()} }} | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, timeout=20, creationflags=0x08000000)
    except Exception:
        pass


ACTIVITY = {"t": time.time()}
IDLE_EXIT_MIN = float(os.environ.get("DREAM_IDLE_EXIT", "0") or 0)  # set by the launcher: stop when no window is open


def app_window_open():
    """Windows: is any Dream Routine app window open (even asleep / discarded by Edge)? None = can't tell."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        found = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(hwnd, _):
            n = u.GetWindowTextLengthW(hwnd)
            if n and u.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                t = buf.value
                if "Dream Routine" in t and "Focus timer" not in t:
                    found.append(t)
            return True
        u.EnumWindows(proto(each), 0)
        return bool(found)
    except Exception:
        return None


def idle_watch():
    """App mode: stop the bubble and the server only when NO Dream Routine window has existed for a while.
    A window that's asleep (Edge sleeping tabs) or a PC that was asleep never counts as 'closed'."""
    step = max(1.0, min(30.0, IDLE_EXIT_MIN * 15))
    last = time.time()
    while True:
        time.sleep(step)
        now = time.time()
        if now - last > step * 3:  # the PC was asleep: give the windows time to wake up and reconnect
            ACTIVITY["t"] = now
        last = now
        if IDLE_EXIT_MIN and now - ACTIVITY["t"] > IDLE_EXIT_MIN * 60 and app_window_open():
            ACTIVITY["t"] = now  # a window is still there (maybe sleeping) — keep serving it
            continue
        if IDLE_EXIT_MIN and now - ACTIVITY["t"] > IDLE_EXIT_MIN * 60:
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} no window for {IDLE_EXIT_MIN} min — stopping")
            stop_widget()
            os._exit(0)


# ---------------- 🔄 restart in place (load a new version without closing the window) ----------------
SERVER = None
CODE_FILES = (os.path.abspath(__file__), os.path.join(APP_DIR, "bot.py"))
CODE_MTIME = [os.path.getmtime(f) for f in CODE_FILES]


def _code_hash():
    h = hashlib.sha256()
    for f in CODE_FILES:
        with open(f, "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()


CODE_HASH = _code_hash()
HANDOFF_REL = A("config/.handoff.json")


def _app_version():
    try:
        with open(os.path.join(APP_DIR, "CHANGELOG.md"), encoding="utf-8") as f:
            vs = re.findall(r"^## v(\d+)\.(\d+)\.(\d+)", f.read(), re.M)
            return "v" + ".".join(map(str, max(tuple(map(int, v)) for v in vs))) if vs else ""
    except OSError:
        return ""


APP_VERSION = _app_version()


def code_changed():
    """True when the code on disk really differs (an undone fix only changes the date, not the content)."""
    global CODE_MTIME
    try:
        now = [os.path.getmtime(f) for f in CODE_FILES]
        if now == CODE_MTIME:
            return False
        if _code_hash() != CODE_HASH:
            return True
        CODE_MTIME = now
        return False
    except OSError:
        return False


def restart_server():
    """Hand the sign-in sessions + bubble token to a fresh copy of this server, start it, then exit."""
    import subprocess, sys
    time.sleep(0.4)  # let the HTTP reply go out first
    BOT.stop()
    for _ in range(50):  # a stopped fix first puts its files back
        if not BOT.status()["busy"]:
            break
        time.sleep(0.1)
    with LOCK:
        live = {k: v for k, v in SESSIONS.items() if v["exp"] > time.time()}
    try:
        write(HANDOFF_REL, json.dumps({"t": time.time(), "sessions": live, "widget": WIDGET["token"]}))
    except Exception:
        pass
    args = [sys.executable, os.path.abspath(__file__), "--wait"]
    try:
        if os.name == "nt" and os.path.basename(sys.executable).lower().startswith("pythonw"):
            subprocess.Popen(args, cwd=APP_DIR, creationflags=0x08000000 | 0x00000008, close_fds=True)  # no window
            push = os.path.join(APP_DIR, "tools", "auto_push.bat")
            if os.path.exists(push):
                subprocess.Popen(["cmd", "/c", push], cwd=APP_DIR, creationflags=0x08000000, close_fds=True)
        elif os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7  # minimised, not focused — same as the Start shortcut's "Dream Server" window
            subprocess.Popen(args, cwd=APP_DIR, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si, close_fds=True)
            push = os.path.join(APP_DIR, "tools", "auto_push.bat")
            if os.path.exists(push):  # same as a normal start: snapshot + push to GitHub in the background
                subprocess.Popen(["cmd", "/c", push], cwd=APP_DIR, creationflags=0x08000000, close_fds=True)
        else:
            subprocess.Popen(args, cwd=APP_DIR, close_fds=True)
    except Exception as e:
        print(f"restart failed: {e}")
        return
    if SERVER:
        SERVER.shutdown()
        SERVER.server_close()
    os._exit(0)


def take_handoff():
    try:
        fp = safe(HANDOFF_REL)
        with open(fp, encoding="utf-8") as f:
            h = json.load(f)
        os.remove(fp)
        if time.time() - h.get("t", 0) < 60:
            SESSIONS.update(h.get("sessions") or {})
            if h.get("widget"):
                WIDGET["token"] = h["widget"]
    except Exception:
        pass


WIDGET_LAUNCH = {"busy": False, "at": 0.0}


def request_widget_launch():
    """Many 🫧 clicks → one launch. Already running → leave it alone (it is told to show its card instead)."""
    now = time.time()
    with LOCK:
        if now - WIDGET.get("seen", 0) < 3:
            WIDGET["show"] = True
            return {"ok": True, "already": True}
        if WIDGET_LAUNCH["busy"] or now - WIDGET_LAUNCH["at"] < 10:
            return {"ok": True, "starting": True}
        WIDGET_LAUNCH["busy"], WIDGET_LAUNCH["at"] = True, now
    try:
        return {"ok": launch_widget()}
    finally:
        with LOCK:
            WIDGET_LAUNCH["busy"] = False


def widget_error():
    """Last error the bubble logged since its most recent start (older lines are history, not news)."""
    try:
        lines = [ln for ln in read(A("config/widget.log"))[-1500:].splitlines() if ln.strip()]
    except Exception:
        return ""
    start = max((i for i, ln in enumerate(lines) if " start v" in ln), default=-1)
    bad = [ln for ln in lines[start + 1:] if any(k in ln for k in ("missing", "cannot", "Traceback", "failed", "Error"))]
    return bad[-1][20:] if bad else ""


# 🔔 native Windows notifications from "Dream Routine" (not "localhost via Microsoft Edge")
AUMID = "DreamRoutine.App"
TOAST = {"ok": False}


def register_app_identity():
    """Windows: register the app's name + icon for notifications (HKCU, no admin) and the dreamroutine: link
    that a click on a notification uses to bring the app to the front. Safe to run on every start."""
    if os.name != "nt":
        return False
    try:
        import shutil, sys, winreg
        local = os.path.join(os.environ.get("LOCALAPPDATA", APP_DIR), "DreamRoutine")
        os.makedirs(local, exist_ok=True)
        png = os.path.join(local, "dream.png")
        shutil.copyfile(os.path.join(APP_DIR, "assets", "icon-256.png"), png)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "Dream Routine")
            winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, png)
            winreg.SetValueEx(k, "IconBackgroundColor", 0, winreg.REG_SZ, "FF5E5CE6")
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.exists(w) else exe
        launcher = os.path.join(APP_DIR, "tools", "launcher.pyw")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\dreamroutine") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:Dream Routine")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\dreamroutine\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}" "{launcher}" --focus "%1"')
        TOAST["ok"] = True
        return True
    except Exception as e:
        print(f"notification identity not registered: {e}")
        return False


def _ps(script):
    import base64 as _b, subprocess
    enc = _b.b64encode(script.encode("utf-16-le")).decode()
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                       capture_output=True, timeout=60, creationflags=0x08000000)
    except Exception as e:  # a slow PowerShell must never crash or spam the server log
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} notification helper: {type(e).__name__}")


def set_startup(enabled):
    """Windows Startup folder: 'Dream Routine (background)' starts the app server at sign-in (no window),
    so a window Edge restores after a restart or sleep never shows 'localhost refused to connect'."""
    if os.name != "nt" or PORT != 8788:
        return False
    import sys
    folder = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")
    lnk = os.path.join(folder, "Dream Routine (background).lnk")
    try:
        if not enabled:
            if os.path.exists(lnk):
                os.remove(lnk)
            return True
        if os.path.exists(lnk):
            return True
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.exists(w) else exe
        launcher = os.path.join(APP_DIR, "tools", "launcher.pyw")
        icon = os.path.join(os.environ.get("LOCALAPPDATA", APP_DIR), "DreamRoutine", "dream.ico")
        _ps("$s=New-Object -ComObject WScript.Shell;"
            f"$l=$s.CreateShortcut('{lnk}');$l.TargetPath='{exe}';$l.Arguments='\"{launcher}\" --boot';"
            f"$l.WorkingDirectory='{APP_DIR}';$l.IconLocation='{icon},0';$l.WindowStyle=7;$l.Save()")
        return True
    except Exception as e:
        print(f"startup shortcut: {e}")
        return False


_PS_HEAD = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;")


def toast_xml(title, body, sticky, page):
    from xml.sax.saxutils import escape, quoteattr
    scen = ' scenario="reminder"' if sticky else ""
    acts = ('<actions><action content="Open" arguments="dreamroutine:' + page + '" activationType="protocol"/>'
            '<action content="Dismiss" arguments="dismiss" activationType="system"/></actions>') if sticky else ""
    return (f'<toast{scen} launch={quoteattr("dreamroutine:" + page)} activationType="protocol">'
            f'<visual><binding template="ToastGeneric"><text>{escape(title)[:120]}</text><text>{escape(body)[:400]}</text>'
            f'</binding></visual><audio src="ms-winsoundevent:Notification.Reminder"/>{acts}</toast>')


def show_toast(title, body, sticky=False, tag="", group="dr", page="today"):
    """Show a Windows toast as 'Dream Routine' in a background thread (PowerShell + WinRT, built into Windows)."""
    if not TOAST["ok"]:
        return False
    xml = toast_xml(title, body, sticky, page).replace("'", "''")
    tag = re.sub(r"[^A-Za-z0-9_-]", "", tag)[:60] or "dr"
    group = re.sub(r"[^A-Za-z0-9_-]", "", group)[:30] or "dr"
    script = (_PS_HEAD + f"$x=New-Object Windows.Data.Xml.Dom.XmlDocument;$x.LoadXml('{xml}');"
              f"$t=New-Object Windows.UI.Notifications.ToastNotification $x;$t.Tag='{tag}';$t.Group='{group}';"
              f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{AUMID}').Show($t)")
    threading.Thread(target=_ps, args=(script,), daemon=True).start()
    return True


def clear_toasts(group):
    """Remove our earlier toasts of one group from the notification centre (e.g. old timer alerts)."""
    if not TOAST["ok"]:
        return False
    group = re.sub(r"[^A-Za-z0-9_-]", "", group)[:30] or "dr"
    script = _PS_HEAD + f"[Windows.UI.Notifications.ToastNotificationManager]::History.RemoveGroup('{group}','{AUMID}')"
    threading.Thread(target=_ps, args=(script,), daemon=True).start()
    return True


def launch_widget():
    """(Re)start the desktop bubble (Windows: pythonw, no console): stops any old copy first."""
    import subprocess, sys
    stop_widget()
    try:  # the server that launches the bubble owns the token file (another copy may have overwritten it)
        write(A("config/widget.token"), WIDGET["token"])
    except Exception:
        pass
    time.sleep(0.4)
    script = os.path.join(APP_DIR, "tools", "timer_widget.pyw")
    if not os.path.exists(script):
        return False
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.name == "nt" and os.path.exists(w):
        exe = w
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen([exe, script, f"http://127.0.0.1:{PORT}"], cwd=APP_DIR, creationflags=flags, close_fds=True)
        return True
    except Exception:
        return False


def seed_starter():
    """Fresh install only (no 03-Daily-Routine.md yet): copy starter/ templates into place. Never overwrites."""
    import shutil
    src = os.path.join(APP_DIR, "starter")
    if not os.path.isdir(src) or os.path.exists(os.path.join(ROOT, "03-Daily-Routine.md")):
        return
    for base, _dirs, files in os.walk(src):
        rel = os.path.relpath(base, src)
        if rel == "app-data" or rel.startswith("app-data" + os.sep):
            dest_dir = os.path.join(APP_DIR, os.path.relpath(base, os.path.join(src, "app-data")))
        else:
            dest_dir = os.path.join(ROOT, rel)
        os.makedirs(dest_dir, exist_ok=True)
        for fn in files:
            d = os.path.join(dest_dir, fn)
            if not os.path.exists(d):
                shutil.copy2(os.path.join(base, fn), d)
    print("First run: starter templates copied next to the app folder.")


if __name__ == "__main__":
    import sys
    if sys.stdout is None or sys.stderr is None:  # windowless (pythonw): keep a log instead of a console
        try:
            _log = open(os.path.join(APP_DIR, "config", "server.log"), "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = _log
        except OSError:
            pass
    seed_starter()
    take_handoff()
    if PORT == 8788:  # test copies on other ports never touch the Windows registry
        register_app_identity()
        threading.Thread(target=set_startup, args=(load_settings()["app"].get("start_with_windows", True),), daemon=True).start()
    if os.name == "nt" and "--wait" not in sys.argv and PORT == 8788:  # test copies (other ports) never touch the real app
        stop_other_servers()  # a normal start always replaces old copies (they would answer with an old token)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Dream Server")
        except Exception:
            pass
    try:
        write(A("config/widget.token"), WIDGET["token"])
    except Exception:
        pass
    print(f"Dream Routine app → http://localhost:{PORT}   (close this window to stop)")
    for attempt in range(60 if "--wait" in sys.argv else 1):  # after 🔄 Restart, wait for the old copy to free the port
        try:
            SERVER = AppServer(("127.0.0.1", PORT), Handler)
            break
        except OSError:
            if attempt >= (59 if "--wait" in sys.argv else 0):
                if PORT != 8788:
                    raise
                print("Another copy of Dream Routine is holding port 8788 — stopping it and trying again…")
                stop_other_servers()
                time.sleep(1.5)
                SERVER = AppServer(("127.0.0.1", PORT), Handler)
                break
            time.sleep(0.25)
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} Dream Routine {APP_VERSION} listening on {PORT}")
    if IDLE_EXIT_MIN:
        threading.Thread(target=idle_watch, daemon=True).start()
    SERVER.serve_forever()
