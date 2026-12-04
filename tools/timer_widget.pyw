"""🫧 Dream Routine desktop bubble — a floating 3D alarm-clock icon that sits on top of every app.

Started by the app (🫧 button) and re-opened automatically with it. Python standard library only (tkinter + ctypes).
- Idle: just the icon (smooth edges + soft shadow via a per-pixel-alpha layered window), gently bobbing up and down.
  Hover: it grows, glows and lifts. A small dot shows the state: purple focus · green break · orange last 5 min · grey paused.
- Tap: a small card opens next to it (subject, time, session, progress, and the right buttons:
  Resume / Pause / Skip break / +5 / +10 / Start). Tap the icon again or ✕ to close.
- Drag: move it anywhere (position remembered). Right-click: menu. Clicking 🫧 in the app again brings it to the front.
The timer itself runs inside Dream Routine; this widget mirrors it (time is computed locally, so it stays smooth).
"""
import json
import math
import os
import socket
import sys
import threading
import time
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.join(HERE, "bubble")
LOG = os.path.join(APP_DIR, "config", "widget.log")
LOCK_PORT = 8790


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


try:
    import tkinter as tk
    import tkinter.font as tkfont
except Exception as _e:  # Python installed without Tcl/Tk
    log(f"tkinter missing: {_e} (reinstall Python with tcl/tk ticked)")
    sys.exit(1)

# ---- single instance: a local socket is the lock; a second launch just asks the first one to show itself ----
_lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    _lock.bind(("127.0.0.1", LOCK_PORT))
    _lock.listen(2)
except OSError:
    try:
        socket.create_connection(("127.0.0.1", LOCK_PORT), timeout=1).sendall(b"show")
    except OSError:
        pass
    sys.exit(0)

try:  # crisp text on high-DPI screens
    import ctypes
    from ctypes import wintypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    ctypes = None

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"
TOKEN_FILE = os.path.join(APP_DIR, "config", "widget.token")
POS_FILE = os.path.join(APP_DIR, "config", "widget.pos")
SZ = 84                      # icon window size (px) — matches the art in tools/bubble
KEY = "#010203"              # transparent colour for the card corners
CARD_W, CARD_H = 286, 168
C = {"bg": "#1d1b35", "bg2": "#26244a", "line": "#3a3760", "fg": "#ffffff", "mut": "#a7a4cc",
     "acc": "#0a84ff", "acc_h": "#3d9bff", "ghost": "#34325a", "ghost_h": "#46437a", "track": "#33315a"}
DOT = {"focus": "#5e5ce6", "break": "#30d158", "last5": "#ff9f0a", "paused": "#8e8e9e"}


def token():
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def call(path, body=None):
    req = urllib.request.Request(BASE + path, headers={"X-Widget-Token": token(), "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=0.8) as r:
        return json.loads(r.read().decode())


def mmss(sec):
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def rounded(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


# ---------- Windows per-pixel alpha (smooth, shadowed icon) ----------
class Layered:
    """Draws premultiplied BGRA art on a borderless window with UpdateLayeredWindow."""

    def __init__(self, root):
        self.ok = False
        if not ctypes or not hasattr(ctypes, "windll"):
            return
        if os.path.exists(os.path.join(APP_DIR, "config", "widget.simple")):
            log("simple mode forced (config/widget.simple exists)")
            return
        try:
            u, g = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
            self.u, self.g = u, g

            class BLEND(ctypes.Structure):
                _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                            ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

            class BIH(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

            class BI(ctypes.Structure):
                _fields_ = [("bmiHeader", BIH), ("bmiColors", wintypes.DWORD * 3)]

            self.BI, self.blend = BI, BLEND(0, 0, 255, 1)
            u.GetParent.restype, u.GetParent.argtypes = wintypes.HWND, [wintypes.HWND]
            u.IsWindowVisible.restype, u.IsWindowVisible.argtypes = wintypes.BOOL, [wintypes.HWND]
            u.GetWindowLongW.restype, u.GetWindowLongW.argtypes = ctypes.c_long, [wintypes.HWND, ctypes.c_int]
            u.SetWindowLongW.restype, u.SetWindowLongW.argtypes = ctypes.c_long, [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            u.UpdateLayeredWindow.restype = wintypes.BOOL
            u.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
                                              wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
                                              ctypes.POINTER(BLEND), wintypes.DWORD]
            g.CreateCompatibleDC.restype, g.CreateCompatibleDC.argtypes = wintypes.HDC, [wintypes.HDC]
            g.CreateDIBSection.restype = wintypes.HBITMAP
            g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BI), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
            g.SelectObject.restype, g.SelectObject.argtypes = wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]
            root.update()
            self.hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
            ex = u.GetWindowLongW(self.hwnd, -20)
            u.SetWindowLongW(self.hwnd, -20, ex | 0x00080000 | 0x00000080)  # WS_EX_LAYERED | WS_EX_TOOLWINDOW
            self.dcs = {}
            for name in os.listdir(ART):
                if name.endswith(".bgra"):
                    with open(os.path.join(ART, name), "rb") as f:
                        self.dcs[name[6:-5]] = self._dc(f.read())   # "clock_n_focus.bgra" -> "n_focus"
            x, y = root.winfo_x(), root.winfo_y()
            res = self.show("n_none", x, y)
            err = ctypes.get_last_error()
            vis = bool(u.IsWindowVisible(self.hwnd))
            log(f"start: hwnd={self.hwnd} tk_id={root.winfo_id()} ex=0x{u.GetWindowLongW(self.hwnd, -20) & 0xffffffff:08x} "
                f"art={len(self.dcs)} ulw={res} err={err} visible={vis} pos=({x},{y}) screen={root.winfo_screenwidth()}x{root.winfo_screenheight()}")
            self.ok = bool(self.dcs) and res and vis
            if not self.ok:  # undo the layered style so the simple mode can draw normally
                u.SetWindowLongW(self.hwnd, -20, ex)
                log("layered drawing failed -> simple mode")
        except Exception as e:
            log(f"layered window unavailable, using simple mode: {e}")
            self.ok = False

    def _dc(self, raw):
        bi = self.BI()
        bi.bmiHeader.biSize = ctypes.sizeof(bi.bmiHeader)
        bi.bmiHeader.biWidth, bi.bmiHeader.biHeight = SZ, -SZ
        bi.bmiHeader.biPlanes, bi.bmiHeader.biBitCount = 1, 32
        bits = ctypes.c_void_p()
        dc = self.g.CreateCompatibleDC(None)
        bmp = self.g.CreateDIBSection(dc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, raw, len(raw))
        self.g.SelectObject(dc, bmp)
        return dc

    def show(self, art, x, y):
        dc = self.dcs.get(art) or self.dcs.get("n_none")
        return bool(self.u.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(wintypes.POINT(int(x), int(y))),
                                               ctypes.byref(wintypes.SIZE(SZ, SZ)), dc,
                                               ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(self.blend), 2))


class Bubble:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#000000")
        self.bx, self.by = self.saved_pos()
        self.root.geometry(f"{SZ}x{SZ}+{self.bx}+{self.by}")
        self.cv = tk.Canvas(self.root, width=SZ, height=SZ, bg="#000000", highlightthickness=0, bd=0, cursor="hand2")
        self.cv.pack()
        self.layer = Layered(self.root)
        if not self.layer.ok:  # fallback: colour-key transparency + PNG
            try:
                self.root.wm_attributes("-transparentcolor", KEY)
            except tk.TclError:
                pass
            self.root.configure(bg=KEY)
            self.cv.configure(bg=KEY)
            self.pngs = {}
        self.f_title = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        self.f_time = tkfont.Font(family="Segoe UI", size=24, weight="bold")
        self.f_small = tkfont.Font(family="Segoe UI", size=8)
        self.f_btn = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.state, self.offset, self.ok = {}, 0.0, False
        self.hover, self.drag, self.card, self.t0, self.btn_hover = False, None, None, time.time(), None
        self.art = None
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_move)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Enter>", lambda e: self.set_hover(True))
        self.cv.bind("<Leave>", lambda e: self.set_hover(False))
        self.cv.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.menu = tk.Menu(self.root, tearoff=0)
        for label, cmd in (("▶  Start / next", "go"), ("⏸  Pause", "pause"), ("▶  Resume", "resume"),
                           ("⏭  Skip break", "skip"), ("➕  5 more minutes", "ext5"), ("➕  10 more minutes", "ext10")):
            self.menu.add_command(label=label, command=lambda c=cmd: self.send(c))
        self.menu.add_separator()
        self.menu.add_command(label="✖  Hide the clock", command=self.root.destroy)
        threading.Thread(target=self.listen, daemon=True).start()
        self.poll()
        self.animate()

    # ---------- "show yourself" requests from a second launch ----------
    def listen(self):
        while True:
            try:
                conn, _ = _lock.accept()
                conn.close()
                self.root.after(0, self.bring_front)
            except OSError:
                return

    def bring_front(self):
        self.root.attributes("-topmost", True)
        self.root.deiconify()
        if not self.card:
            self.toggle_card()

    # ---------- position ----------
    def saved_pos(self):
        x, y = self.root.winfo_screenwidth() - SZ - 40, self.root.winfo_screenheight() - SZ - 120
        try:
            with open(POS_FILE, encoding="utf-8") as f:
                p = json.load(f)
                x, y = int(p["x"]), int(p["y"])
        except Exception:
            pass
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        return max(0, min(sw - SZ, x)), max(0, min(sh - SZ, y))

    def save_pos(self):
        try:
            with open(POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": self.bx, "y": self.by}, f)
        except OSError:
            pass

    # ---------- state helpers ----------
    def numbers(self):
        s = self.state
        if not self.ok or not s:
            return None, 0, "Dream Routine is closed"
        now = time.time() * 1000 + self.offset
        if s.get("mode") == "stopwatch":
            el = s.get("swAcc", 0) + ((now - s.get("swStart", 0)) / 1000 if s.get("running") else 0)
            return el, (el % 3600) / 3600, "Stopwatch"
        total = max(1, s.get("total", 1))
        if not s.get("active"):
            return total, 0, "Ready to focus"
        rem = max(0, (s.get("endAt", 0) - now) / 1000) if s.get("running") else s.get("left", 0)
        lbl = ("Long break" if s.get("phase") == "long" else "Break") if self.is_break() else f"Session {s.get('session', 1)} of {s.get('sessions', 1)}"
        lbl += " · waiting for you" if s.get("waiting") else ("" if s.get("running") else " · paused")
        return rem, 1 - rem / total, lbl

    def is_break(self):
        return self.state.get("phase") in ("break", "long")

    def status(self, rem):
        s = self.state
        if not self.ok or not s or not s.get("active"):
            return "none"
        if self.is_break():
            return "break"
        if s.get("waiting") or not s.get("running"):
            return "paused"
        if s.get("work") and s.get("mode") == "timer" and rem is not None and rem <= 300:
            return "last5"
        return "focus"

    # ---------- icon + floating animation ----------
    def set_hover(self, on):
        self.hover = on

    def animate(self):
        if not self.drag:
            bob = 0 if self.card else 3 * math.sin((time.time() - self.t0) * 2 * math.pi / 3.2)
            lift = -3 if self.hover else 0
            rem, _, _ = self.numbers()
            art = ("h_" if self.hover else "n_") + self.status(rem)
            self.paint(art, self.bx, self.by + bob + lift)
        self.root.after(33, self.animate)

    def paint(self, art, x, y):
        if self.layer.ok:
            self.layer.show(art, x, y)
            return
        self.root.geometry(f"+{int(x)}+{int(y)}")
        if art != self.art:  # simple mode: PNG on a colour key
            self.art = art
            if art not in self.pngs:
                try:
                    self.pngs[art] = tk.PhotoImage(file=os.path.join(ART, f"clock_{art}.png"))
                except tk.TclError:
                    self.pngs[art] = None
            self.cv.delete("all")
            if self.pngs[art]:
                self.cv.create_image(SZ / 2, SZ / 2, image=self.pngs[art])
            else:
                self.cv.create_text(SZ / 2, SZ / 2, text="⏰", font=("Segoe UI Emoji", 24))

    # ---------- mouse ----------
    def on_press(self, e):
        self.drag = {"x": e.x_root, "y": e.y_root, "bx": self.bx, "by": self.by, "moved": False}

    def on_move(self, e):
        d = self.drag
        if not d:
            return
        dx, dy = e.x_root - d["x"], e.y_root - d["y"]
        if abs(dx) + abs(dy) > 4:
            d["moved"] = True
        if d["moved"]:
            self.bx, self.by = d["bx"] + dx, d["by"] + dy
            rem, _, _ = self.numbers()
            self.paint("h_" + self.status(rem), self.bx, self.by)
            if self.card:
                self.place_card()

    def on_release(self, e):
        d, self.drag = self.drag, None
        if d and d["moved"]:
            return self.save_pos()
        self.toggle_card()

    # ---------- data ----------
    def send(self, cmd):
        try:
            call("/api/widget/cmd", {"cmd": cmd})
        except Exception:
            pass

    def poll(self):
        try:
            r = call("/api/widget/state")
            self.state, self.offset, self.ok = r.get("state") or {}, r.get("now", 0) - time.time() * 1000, True
        except Exception:
            self.ok = False
        self.root.after(1000, self.poll)

    # ---------- the details card ----------
    def toggle_card(self):
        if self.card:
            self.card.destroy()
            self.card = None
            return
        c = tk.Toplevel(self.root)
        c.overrideredirect(True)
        c.attributes("-topmost", True)
        try:
            c.wm_attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        c.configure(bg=KEY)
        self.card = c
        self.ccv = tk.Canvas(c, width=CARD_W, height=CARD_H, bg=KEY, highlightthickness=0, bd=0)
        self.ccv.pack()
        self.cgen = getattr(self, 'cgen', 0) + 1
        self.ccv.bind("<Motion>", self.card_motion)
        self.ccv.bind("<Leave>", lambda e: self.card_motion(None))
        self.ccv.bind("<Button-1>", self.card_click)
        self.place_card()
        self.draw_card(gen=self.cgen)

    def place_card(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = self.bx - CARD_W - 6 if self.bx + SZ + CARD_W + 6 > sw else self.bx + SZ + 2
        y = min(max(8, self.by + SZ / 2 - CARD_H / 2), sh - CARD_H - 48)
        self.card.geometry(f"{CARD_W}x{CARD_H}+{int(x)}+{int(y)}")

    def buttons(self):
        s = self.state
        if not self.ok:
            return []
        timer = s.get("mode") == "timer"
        if not s.get("active"):
            return [("▶  Start focus", "start", True)]
        if self.is_break():
            if s.get("waiting"):
                return [("☕  Start break", "go", True), ("⏭  Skip break", "skip", False)]
            return [("⏸  Pause", "pause", False) if s.get("running") else ("▶  Resume", "resume", True), ("⏭  Skip break", "skip", False)]
        if s.get("waiting"):
            return [("▶  Start session", "go", True)]
        first = ("⏸  Pause", "pause", False) if s.get("running") else ("▶  Resume", "resume", True)
        return [first] + ([("+5", "ext5", False), ("+10", "ext10", False)] if timer else [])

    def card_motion(self, e):
        hit = None
        if e is not None:
            for x0, y0, x1, y1, cmd in getattr(self, "hits", []):
                if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                    hit = cmd
        if hit != self.btn_hover:
            self.btn_hover = hit
            self.ccv.config(cursor="hand2" if hit else "")
            self.draw_card(once=True)

    def card_click(self, e):
        if CARD_W - 34 <= e.x <= CARD_W - 8 and 8 <= e.y <= 34:
            return self.toggle_card()
        for x0, y0, x1, y1, cmd in getattr(self, "hits", []):
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self.send(cmd)
                self.ccv.after(120, lambda: self.draw_card(once=True))

    def draw_card(self, once=False, gen=None):
        if not self.card or (gen is not None and gen != self.cgen):
            return
        cv, s = self.ccv, self.state
        cv.delete("all")
        rem, prog, lbl = self.numbers()
        st = self.status(rem)
        col = DOT.get(st, "#5e5ce6")
        # shadow + body + top highlight (layered look like the app's glass cards)
        rounded(cv, 3, 5, CARD_W - 1, CARD_H - 1, 18, fill="#0d0c1c", outline="")
        rounded(cv, 1, 1, CARD_W - 3, CARD_H - 4, 18, fill=C["bg"], outline=C["line"], width=1)
        rounded(cv, 2, 2, CARD_W - 4, 46, 16, fill=C["bg2"], outline="")
        cv.create_rectangle(2, 30, CARD_W - 4, 46, fill=C["bg"], outline="")
        cv.create_rectangle(14, 4, CARD_W - 16, 5, fill=col, outline="")   # accent line
        # header: status dot + subject + close
        cv.create_oval(16, 15, 26, 25, fill=col, outline="")
        title = (s.get("label") or "Focus") if (self.ok and s) else "Dream Routine"
        cv.create_text(34, 20, text=title, anchor="w", fill=C["fg"], font=self.f_title)
        cv.create_text(CARD_W - 21, 20, text="✕", fill=C["mut"], font=self.f_title)
        # time + status
        cv.create_text(16, 62, text=mmss(rem) if rem is not None else "--:--", anchor="w", fill=C["fg"], font=self.f_time)
        cv.create_text(CARD_W - 16, 66, text=lbl.split(" · ")[0], anchor="e", fill=col, font=self.f_btn)
        extra = " · ".join(lbl.split(" · ")[1:])
        cv.create_text(16, 88, text=extra or ("Focus on one thing" if st == "focus" else ""), anchor="w", fill=C["mut"], font=self.f_small)
        # progress bar
        rounded(cv, 16, 100, CARD_W - 18, 106, 3, fill=C["track"], outline="")
        if prog > 0:
            rounded(cv, 16, 100, max(22, 16 + (CARD_W - 34) * min(1, prog)), 106, 3, fill=col, outline="")
        # buttons
        self.hits = []
        btns = self.buttons()
        if not btns:
            cv.create_text(16, 132, text="Open Dream Routine to start a session", anchor="w", fill=C["mut"], font=self.f_small)
        x = 16
        for text, cmd, primary in btns:
            bw = self.f_btn.measure(text) + 26
            hov = self.btn_hover == cmd
            fill = (C["acc_h"] if hov else C["acc"]) if primary else (C["ghost_h"] if hov else C["ghost"])
            y0 = 118 - (2 if hov else 0)
            rounded(cv, x, y0 + 3, x + bw, y0 + 33, 12, fill="#0d0c1c", outline="")          # button shadow
            rounded(cv, x, y0, x + bw, y0 + 30, 12, fill=fill, outline="#5a57a0" if (hov and not primary) else "")
            cv.create_text(x + bw / 2, y0 + 15, text=text, fill=C["fg"], font=self.f_btn)
            self.hits.append((x, 114, x + bw, 152, cmd))
            x += bw + 8
        if not once and gen is not None:
            self.root.after(250, lambda: self.draw_card(gen=gen))

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        Bubble().run()
    except Exception:
        import traceback
        log(traceback.format_exc())
