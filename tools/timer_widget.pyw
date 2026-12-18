"""🫧 Dream Routine desktop bubble — a floating 3D alarm-clock icon that sits on top of every app.

Started by the app (🫧 button) and re-opened automatically with it. Python standard library only (tkinter + ctypes + zlib).
- Idle: just the icon (per-pixel-alpha layered window: smooth edges, soft shadow), gently floating up and down.
  The float is pre-rendered in half-pixel steps (tools/bubble/frames.bin) and the window never moves, so it is smooth.
  At rest it is slightly see-through (92%); on hover it fades in fully, grows, glows and lifts.
  A small dot shows the state: purple focus · green break · orange last 5 min · grey paused.
- Tap: a small card opens next to it (subject, time, status, progress, and the right buttons for the state).
- Right-click: a styled menu. Drag: move it anywhere (position remembered).
The timer itself runs inside Dream Routine; this widget mirrors it (time is computed locally, so it stays smooth).
"""
import json
import math
import os
import socket
import struct
import sys
import threading
import time
import urllib.request
import zlib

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
W, H = 84, 100                # icon window (matches frames.bin)
KEY = "#010203"               # transparent colour for card/menu corners
CARD_W, CARD_H = 380, 206
C = {"bg": "#1b1a33", "head": "#24224a", "line": "#3b3866", "fg": "#ffffff", "mut": "#a9a6cf", "dim": "#7d7aa6",
     "acc": "#0a84ff", "acc_h": "#3d9bff", "ghost": "#33315c", "ghost_h": "#45427c", "track": "#302e55", "shadow": "#0c0b19"}
# button styles: (gradient top, gradient bottom, border, text) — normal and hover
_PRIMARY = (("#8e8cff", "#5e5ce6", "#a9a7ff", "#ffffff"), ("#a3a1ff", "#7270f2", "#d0cfff", "#ffffff"))
BTN = {
    "start": _PRIMARY, "go": _PRIMARY, "resume": _PRIMARY,
    "pause": (("#3d3b78", "#2f2d60", "#57549a", "#e6e4ff"), ("#4b4892", "#3a3874", "#7a77c4", "#ffffff")),
    "skip": (("#3a2d66", "#2c2250", "#6b55c8", "#d4c6ff"), ("#4a3a80", "#382b66", "#9a84f0", "#ffffff")),
    "bpause": (("#1f4d3a", "#173b2d", "#2f8f62", "#b8f5d4"), ("#28634a", "#1e4c39", "#3fbf82", "#ffffff")),
    "bskip": (("#2fbf71", "#1f9a58", "#6fe0a3", "#ffffff"), ("#45d184", "#28ad66", "#a3f0c6", "#ffffff")),
    "ext1": (("#3d3020", "#2e2418", "#8a6a2c", "#ffc46b"), ("#4d3c24", "#3a2d1c", "#c99535", "#ffd89a")),
    "ext2": (("#3d3020", "#2e2418", "#8a6a2c", "#ffc46b"), ("#4d3c24", "#3a2d1c", "#c99535", "#ffd89a")),
    "ext5": (("#3d3020", "#2e2418", "#8a6a2c", "#ffc46b"), ("#4d3c24", "#3a2d1c", "#c99535", "#ffd89a")),
    "ext10": (("#40261f", "#311c18", "#93503d", "#ff9e80"), ("#52302a", "#3e231e", "#d06a50", "#ffc1ad")),
    "open": (("#2c2a52", "#2c2a52", "#45427c", "#b9b6ff"), ("#3d3a72", "#3d3a72", "#7d7bff", "#ffffff")),
}


def _mix(a, b, t):
    a, b = int(a[1:], 16), int(b[1:], 16)
    return "#" + "".join(f"{round(((a >> s) & 255) * (1 - t) + ((b >> s) & 255) * t):02x}" for s in (16, 8, 0))


def pill_pixels(w, h, top, bot, border, bg, shadow, ss=3):
    """Anti-aliased pill button as rows of '#rrggbb' (supersampled ss×ss), blended onto the card colour.
    Image is h+4 px tall: the pill sits on top, a soft shadow peeks out 3 px below it."""
    def rgb(c):
        v = int(c[1:], 16)
        return (v >> 16) & 255, (v >> 8) & 255, v & 255
    B, BO, SH = rgb(bg), rgb(border), rgb(shadow)
    T, Bt = rgb(top), rgb(bot)
    r = h / 2.0
    rows = []
    for py in range(h + 4):
        row = []
        for px in range(w):
            acc = [0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    x, y = px + (sx + 0.5) / ss, py + (sy + 0.5) / ss
                    cx = min(max(x, r), w - r)
                    d = math.hypot(x - cx, y - r)            # distance from the pill's centre line
                    ds = math.hypot(x - cx, y - r - 3)        # same, for the shadow 3 px lower
                    col = B
                    if ds <= r:
                        col = tuple(b * 0.45 + s_ * 0.55 for b, s_ in zip(B, SH))
                    if d <= r:
                        if d >= r - 1.15:
                            col = BO
                        else:
                            t = min(1.0, max(0.0, y / h))
                            col = tuple(a * (1 - t) + b * t for a, b in zip(T, Bt))
                            if y < 3.2:  # glossy top highlight
                                col = tuple(c + (255 - c) * 0.18 for c in col)
                    for i in range(3):
                        acc[i] += col[i]
            n = ss * ss
            row.append("#%02x%02x%02x" % tuple(int(round(a / n)) for a in acc))
        rows.append(row)
    return rows


_PILLS = {}


def shade(key):
    """Soft glow under a button: lavender for start/resume, green for break buttons, dark otherwise."""
    return "#3a3880" if key in ("start", "go", "resume") else "#1d5a3c" if key in ("bskip", "bpause") else C["shadow"]


def pill_image(w, h, top, bot, border, bg, shadow):
    key = (w, h, top, bot, border, bg, shadow)
    img = _PILLS.get(key)
    if img is None:
        img = tk.PhotoImage(width=w, height=h + 4)
        img.put(" ".join("{" + " ".join(r) + "}" for r in pill_pixels(w, h, top, bot, border, bg, shadow)))
        _PILLS[key] = img
    return img


def grad_pill(cv, x0, y0, x1, y1, top, bot, border):
    """Rounded pill with a soft top-to-bottom gradient and a 1 px border."""
    h = y1 - y0
    r = h / 2
    for i in range(int(h)):
        dy = i + 0.5 - r
        dx = r - math.sqrt(max(0.0, r * r - dy * dy))
        cv.create_line(x0 + dx + 0.5, y0 + i, x1 - dx - 0.5, y0 + i, fill=_mix(top, bot, i / max(1, h - 1)))
    cv.create_line(x0 + r, y0 + 1, x1 - r, y0 + 1, fill=_mix(top, "#ffffff", 0.25))  # glossy top edge
    rounded(cv, x0, y0, x1, y1, int(r), fill="", outline=border, width=1)
DOT = {"focus": "#7d7bff", "break": "#30d158", "last5": "#ff9f0a", "paused": "#9a9ab0", "none": "#7d7bff"}
REST_ALPHA, HOVER_ALPHA = 235, 255
MODE_FILE = os.path.join(APP_DIR, "config", "widget.mode")   # "time" (default) or "icon"
PILL_W, PILL_H = 72, 24      # small time caption under the clock


def token():
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local app: never via a (corporate) proxy


def call(path, body=None):
    req = urllib.request.Request(BASE + path, headers={"X-Widget-Token": token(), "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET")
    with _OPENER.open(req, timeout=1.5) as r:
        return json.loads(r.read().decode())


def mmss(sec):
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def rounded(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def popup_window(root, w, h):
    t = tk.Toplevel(root)
    t.overrideredirect(True)
    t.attributes("-topmost", True)
    try:
        t.wm_attributes("-transparentcolor", KEY)
        t.wm_attributes("-alpha", 0.97)
    except tk.TclError:
        pass
    t.configure(bg=KEY)
    cv = tk.Canvas(t, width=w, height=h, bg=KEY, highlightthickness=0, bd=0)
    cv.pack()
    return t, cv


# ---------- Windows per-pixel alpha (smooth, shadowed icon) ----------
class Layered:
    """Shows pre-rendered premultiplied BGRA frames on a borderless window with UpdateLayeredWindow."""

    def __init__(self, root):
        self.ok, self.dcs = False, {}
        if not ctypes or not hasattr(ctypes, "windll"):
            return
        if os.path.exists(os.path.join(APP_DIR, "config", "widget.simple")):
            log("simple mode forced (config/widget.simple exists)")
            return
        try:
            with open(os.path.join(ART, "frames.bin"), "rb") as f:
                data = f.read()
            n = struct.unpack("<I", data[:4])[0]
            meta = json.loads(data[4:4 + n].decode())
            self.blob, self.index, self.offs = zlib.decompress(data[4 + n:]), meta["index"], meta["offs"]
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

            self.BI, self.BLEND = BI, BLEND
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
            x, y = root.winfo_x(), root.winfo_y()
            res = self.show("n_none", 0.0, x, y, REST_ALPHA)
            err = ctypes.get_last_error()
            vis = bool(u.IsWindowVisible(self.hwnd))
            log(f"start v3.4: ulw={res} err={err} visible={vis} frames={len(self.index)} pos=({x},{y}) screen={root.winfo_screenwidth()}x{root.winfo_screenheight()}")
            self.ok = res and vis
            if not self.ok:
                u.SetWindowLongW(self.hwnd, -20, ex)
                log("layered drawing failed -> simple mode")
        except Exception as e:
            log(f"layered window unavailable, using simple mode: {e}")
            self.ok = False

    def _dc(self, key):
        if key in self.dcs:
            return self.dcs[key]
        off, ln = self.index[key]
        bi = self.BI()
        bi.bmiHeader.biSize = ctypes.sizeof(bi.bmiHeader)
        bi.bmiHeader.biWidth, bi.bmiHeader.biHeight = W, -H
        bi.bmiHeader.biPlanes, bi.bmiHeader.biBitCount = 1, 32
        bits = ctypes.c_void_p()
        dc = self.g.CreateCompatibleDC(None)
        bmp = self.g.CreateDIBSection(dc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, self.blob[off:off + ln], ln)
        self.g.SelectObject(dc, bmp)
        self.dcs[key] = dc
        return dc

    def show(self, art, offset, x, y, alpha):
        o = min(self.offs, key=lambda v: abs(v - offset))
        key = f"{art}_{o:+.1f}"
        if key not in self.index:
            key = f"n_none_{0:+.1f}"
        blend = self.BLEND(0, 0, max(0, min(255, int(alpha))), 1)
        return bool(self.u.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(wintypes.POINT(int(x), int(y))),
                                               ctypes.byref(wintypes.SIZE(W, H)), self._dc(key),
                                               ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend), 2))


class Bubble:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#000000")
        self.bx, self.by = self.saved_pos()
        self.root.geometry(f"{W}x{H}+{self.bx}+{self.by}")
        self.cv = tk.Canvas(self.root, width=W, height=H, bg="#000000", highlightthickness=0, bd=0, cursor="hand2")
        self.cv.pack()
        self.layer = Layered(self.root)
        self.pngs, self.art = {}, None
        if not self.layer.ok:  # fallback: colour-key transparency + PNG
            try:
                self.root.wm_attributes("-transparentcolor", KEY)
            except tk.TclError:
                pass
            self.root.configure(bg=KEY)
            self.cv.configure(bg=KEY)
        # pixel-sized fonts (negative = px) so display scaling can't misalign the card
        self.f_title = tkfont.Font(family="Segoe UI Semibold", size=-14)
        self.f_time = tkfont.Font(family="Segoe UI", size=-34, weight="bold")
        self.f_state = tkfont.Font(family="Segoe UI Semibold", size=-13)
        self.f_small = tkfont.Font(family="Segoe UI", size=-12)
        self.f_btn = tkfont.Font(family="Segoe UI Semibold", size=-13)
        self.f_menu = tkfont.Font(family="Segoe UI", size=-13)
        self.state, self.offset, self.ok = {}, 0.0, False
        self.hover, self.drag, self.card, self.menu = False, None, None, None
        self.t0, self.btn_hover, self.menu_hover = time.time(), None, None
        self.cur_off, self.cur_alpha, self.cgen, self.mgen = 0.0, float(REST_ALPHA), 0, 0
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_move)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Enter>", lambda e: setattr(self, "hover", True))
        self.cv.bind("<Leave>", lambda e: setattr(self, "hover", False))
        self.cv.bind("<Button-3>", lambda e: self.toggle_menu())
        self.pill = None
        self.shake_until, self.last_alert, self.alert_key = 0.0, 0.0, None
        try:
            with open(MODE_FILE, encoding="utf-8") as f:
                self.mode = f.read().strip() or "time"
        except OSError:
            self.mode = "time"
        self.f_pill = tkfont.Font(family="Segoe UI", size=-13, weight="bold")
        self.f_pill_s = tkfont.Font(family="Segoe UI Semibold", size=-10)
        threading.Thread(target=self.listen, daemon=True).start()
        self.poll()
        self.animate()
        self.root.after(900, self.warm_pills)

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
        if not self.card:
            self.toggle_card()

    # ---------- position ----------
    def saved_pos(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = sw - W - 40, sh - H - 120
        try:
            with open(POS_FILE, encoding="utf-8") as f:
                p = json.load(f)
                x, y = int(p["x"]), int(p["y"])
        except Exception:
            pass
        return max(0, min(sw - W, x)), max(0, min(sh - H, y))

    def save_pos(self):
        try:
            with open(POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": self.bx, "y": self.by}, f)
        except OSError:
            pass

    # ---------- state helpers ----------
    def is_break(self):
        return self.state.get("phase") in ("break", "long")

    def numbers(self):
        s = self.state
        if not self.ok or not s:
            return None, 0, "Closed", "Open Dream Routine to start"
        now = time.time() * 1000 + self.offset
        if s.get("mode") == "stopwatch":
            el = s.get("swAcc", 0) + ((now - s.get("swStart", 0)) / 1000 if s.get("running") else 0)
            return el, (el % 3600) / 3600, "Stopwatch", "running" if s.get("running") else "paused"
        total = max(1, s.get("total", 1))
        if not s.get("active"):
            return total, 0, "Ready", "Start when you are"
        rem = max(0, (s.get("endAt", 0) - now) / 1000) if s.get("running") else s.get("left", 0)
        head = ("Long break" if s.get("phase") == "long" else "Break") if self.is_break() else ("Revision" if s.get("phase") == "rev" else "Focus")
        sub = f"Session {s.get('session', 1)} of {s.get('sessions', 1)}"
        sub += " · waiting for you" if s.get("waiting") else ("" if s.get("running") else " · paused")
        return rem, 1 - rem / total, head, sub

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

    # ---------- smooth floating animation (window stays still; frames move in half-pixel steps) ----------
    def animate(self):
        if not self.drag:
            target = -3.0 if self.hover else (0.0 if self.card else 3.2 * math.sin((time.time() - self.t0) * 2 * math.pi / 3.6))
            self.cur_off += (target - self.cur_off) * (0.18 if self.hover else 0.35)
            self.cur_alpha += ((HOVER_ALPHA if (self.hover or self.card) else REST_ALPHA) - self.cur_alpha) * 0.2
            rem, _, _, _ = self.numbers()
            st = self.status(rem)
            self.alert_check(st)
            dx = round(4 * math.sin(time.time() * 38)) if time.time() < self.shake_until else 0
            self.paint(("h_" if self.hover else "n_") + st, self.cur_off, dx)
        self.root.after(30, self.animate)

    def alert_check(self, st):
        """The app raised a countdown alert (10 / 5 / 1 min): wiggle for 2 s (the app plays the sound)."""
        key = self.state.get("alert") or 0
        now = time.time()
        if key and key != self.alert_key:
            first = self.alert_key is None
            self.alert_key = key
            if not first or now - key / 1000 < 10:  # don't replay an old alert when the bubble starts
                self.last_alert, self.shake_until = now, now + 2.0

    def show_time(self):
        s = self.state
        return self.mode == "time" and self.ok and bool(s) and bool(s.get("active"))

    def sync_pill(self, off):
        """Small time caption under the clock icon while a session is active."""
        if self.show_time():
            if not self.pill:
                self.pill, self.pcv = popup_window(self.root, PILL_W, PILL_H)
                for ev, fn in (("<ButtonPress-1>", self.on_press), ("<B1-Motion>", self.on_move), ("<ButtonRelease-1>", self.on_release)):
                    self.pcv.bind(ev, fn)
                self.pcv.bind("<Enter>", lambda e: setattr(self, "hover", True))
                self.pcv.bind("<Leave>", lambda e: setattr(self, "hover", False))
                self.pcv.bind("<Button-3>", lambda e: self.toggle_menu())
                self.pcv.config(cursor="hand2")
            x = self.bx + (W - PILL_W) / 2
            y = self.by + H - 12
            self.pill.geometry(f"{PILL_W}x{PILL_H}+{int(x)}+{int(y)}")
            self.draw_pill()
            return True
        if self.pill:
            self.pill.destroy()
            self.pill = None
        return False

    def draw_pill(self):
        cv = self.pcv
        cv.delete("all")
        rem, prog, head, sub = self.numbers()
        st = self.status(rem)
        col = DOT[st]
        hov = self.hover
        rounded(cv, 1, 1, PILL_W - 2, PILL_H - 2, 11, fill=C["head"] if hov else C["bg"], outline=col, width=1)
        cv.create_oval(9, PILL_H / 2 - 3, 15, PILL_H / 2 + 3, fill=col, outline="")
        cv.create_text(PILL_W / 2 + 5, PILL_H / 2, text=mmss(rem) if rem is not None else "--:--", fill=C["fg"], font=self.f_pill)

    def paint(self, art, off, dx=0):
        self.sync_pill(off)  # small time caption under the icon while a session runs
        if self.layer.ok:
            self.layer.show(art, off, self.bx + dx, self.by, self.cur_alpha)
            return
        self.root.geometry(f"+{int(self.bx)}+{int(self.by + round(off))}")
        if art != self.art:
            self.art = art
            if art not in self.pngs:
                try:
                    self.pngs[art] = tk.PhotoImage(file=os.path.join(ART, f"clock_{art}.png"))
                except tk.TclError:
                    self.pngs[art] = None
            self.cv.delete("all")
            if self.pngs[art]:
                self.cv.create_image(W / 2, H / 2, image=self.pngs[art])
            else:
                self.cv.create_text(W / 2, H / 2, text="⏰", font=("Segoe UI Emoji", 24))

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
            if not self.layer.ok:
                self.root.geometry(f"+{self.bx}+{self.by}")
            rem, _, _, _ = self.numbers()
            self.paint("h_" + self.status(rem), self.cur_off)
            if self.card:
                self.place(self.card, CARD_W, CARD_H)
            if self.menu:
                self.close_menu()

    def on_release(self, e):
        d, self.drag = self.drag, None
        if d and d["moved"]:
            return self.save_pos()
        self.close_menu()
        self.toggle_card()

    def style_key(self, cmd):
        """Break buttons are green (break colour); everything else keeps its own colour."""
        if self.is_break():
            return {"pause": "bpause", "resume": "bskip", "skip": "bskip", "go": "bskip"}.get(cmd, cmd)
        return cmd

    def warm_pills(self, todo=None):
        """Render every button image in the background (one per 40 ms) so the card opens instantly."""
        if todo is None:
            labels = [("▶  Start focus", "start"), ("☕  Start break", "go"), ("⏭  Skip break", "skip"), ("▶  Start session", "go"),
                      ("⏸  Pause", "pause"), ("▶  Resume", "resume"), ("+5 min", "ext5"), ("+10 min", "ext10"), ("⏭  Done", "skip"), ("📝  Start revision", "go"), ("⏭  Skip revision", "skip"), ("⏭  Skip", "skip"), ("⏸  Pause", "bpause"), ("⏭  Skip break", "bskip"), ("▶  Resume", "bskip"), ("☕  Start break", "bskip")]
            todo = [(t, c, h) for t, c in labels for h in (0, 1)]
        if not todo or not hasattr(self, "f_btn"):
            return
        text, cmd, hov = todo.pop(0)
        try:
            top, bot, border, _ = BTN[cmd][hov] if cmd in BTN else BTN["pause"][hov]
            pill_image(int(self.f_btn.measure(text) + 22), 28, top, bot, border, C["bg"],
                       shade(cmd))
        except Exception as e:
            return log(f"warm pills: {e}")
        self.root.after(40, lambda: self.warm_pills(todo))

    # ---------- actions ----------
    def hide(self):
        """Same as 'Bubble: Off' in the app: tell the app, then close."""
        self.send("bubbleoff", repoll=False)
        self.root.after(150, self.root.destroy)

    def open_app(self):
        """Bring the Dream Routine window to the front (restore if minimised) and open the Focus page."""
        self.send("focuspage", repoll=False)
        if not ctypes or not hasattr(ctypes, "windll"):
            return
        try:
            u = ctypes.windll.user32
            found = []
            proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def each(hwnd, _):
                n = u.GetWindowTextLengthW(hwnd)
                if n and u.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(hwnd, buf, n + 1)
                    if "Dream Routine" in buf.value and "Focus timer" not in buf.value:
                        found.append(hwnd)
                return True

            u.EnumWindows(proto(each), 0)
            if not found:
                log("open app: no Dream Routine window found")
            for hwnd in found[:1]:
                if u.IsIconic(hwnd):
                    u.ShowWindow(hwnd, 9)  # SW_RESTORE
                u.keybd_event(0x12, 0, 0, 0)  # tap Alt so Windows allows the focus change
                u.keybd_event(0x12, 0, 2, 0)
                u.SetForegroundWindow(hwnd)
        except Exception as e:
            log(f"open app failed: {e}")

    # ---------- data ----------
    def send(self, cmd, repoll=True):
        try:
            call("/api/widget/cmd", {"cmd": cmd})
        except Exception:
            pass
        if repoll:  # pick up the result quickly instead of waiting for the next poll
            for ms in (250, 600, 1000):
                self.root.after(ms, self.poll_once)

    def poll_once(self):
        try:
            r = call("/api/widget/state")
            self.state, self.offset, self.ok = r.get("state") or {}, r.get("now", 0) - time.time() * 1000, True
            if self.card:
                self.draw_card()
        except Exception:
            pass

    def poll(self):
        try:
            r = call("/api/widget/state")
            self.state, self.offset, self.ok = r.get("state") or {}, r.get("now", 0) - time.time() * 1000, True
            if r.get("show"):  # 🫧 clicked in the app while the clock is already running
                self.bring_front()
            if r.get("app_closed") or r.get("browser_age", 0) > 90:  # every Dream Routine window is closed → the timer isn't running anywhere
                log("app window closed — bubble closes (it comes back with the app)")
                return self.root.destroy()
        except Exception as e:
            if self.ok or not getattr(self, "_logged_fail", False):
                hint = " (token mismatch: an old app server answered — click 🔄 in the app or run Start Dream App)" if "403" in str(e) else ""
                log(f"cannot reach the app at {BASE}: {type(e).__name__}: {e}{hint}")
                self._logged_fail = True
            self.ok = False
        self.root.after(700, self.poll)

    def place(self, win, w, h, below=False):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = self.bx - w - 4 if self.bx + W + w + 4 > sw else self.bx + W - 6
        y = self.by + (H - h) / 2 if not below else self.by + 24
        y = min(max(8, y), sh - h - 48)
        win.geometry(f"{w}x{h}+{int(x)}+{int(y)}")

    # ---------- the details card ----------
    def toggle_card(self):
        if self.card:
            self.card.destroy()
            self.card = None
            return
        self.card, self.ccv = popup_window(self.root, CARD_W, CARD_H)
        self.cgen += 1
        self.ccv.bind("<Motion>", self.card_motion)
        self.ccv.bind("<Leave>", lambda e: self.card_motion(None))
        self.ccv.bind("<Button-1>", self.card_click)
        self.place(self.card, CARD_W, CARD_H)
        self.draw_card(gen=self.cgen)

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
            first = ("⏸  Pause", "pause", False) if s.get("running") else ("▶  Resume", "resume", True)
            return [first, ("⏭  Skip break", "skip", False)]  # drawn in green (see BTN_BREAK)
        if s.get("phase") == "rev":
            if s.get("waiting"):
                return [("📝  Start revision", "go", True), ("⏭  Skip", "skip", False)]
            first = ("⏸  Pause", "pause", False) if s.get("running") else ("▶  Resume", "resume", True)
            return [first, ("⏭  Skip revision", "skip", False)]
        if s.get("waiting"):
            return [("▶  Start session", "go", True)]
        first = ("⏸  Pause", "pause", False) if s.get("running") else ("▶  Resume", "resume", True)
        if timer and self.status(self.numbers()[0]) == "last5":  # last 5 minutes: small top-ups
            return [first, ("+1", "ext1", False), ("+2", "ext2", False), ("+5 min", "ext5", False), ("⏭  Done", "skip", False)]
        return [first] + ([("+5 min", "ext5", False), ("+10 min", "ext10", False), ("⏭  Done", "skip", False)] if timer else [])

    def card_motion(self, e):
        hit = None
        if e is not None:
            for x0, y0, x1, y1, cmd in getattr(self, "hits", []):
                if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                    hit = cmd
        if hit != self.btn_hover:
            self.btn_hover = hit
            self.ccv.config(cursor="hand2" if hit else "")
            self.draw_card()

    def card_click(self, e):
        for x0, y0, x1, y1, cmd in getattr(self, "hits", []):
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                if cmd == "close":
                    return self.toggle_card()
                if cmd == "open":
                    return self.open_app()
                if time.time() < getattr(self, "busy_until", 0):  # double-click guard: wait for the app to answer
                    return
                self.busy_until = time.time() + 1.2
                self.send(cmd)
                self.ccv.after(150, self.draw_card)

    def draw_card(self, gen=None):
        if not self.card or (gen is not None and gen != self.cgen):
            return
        cv, s = self.ccv, self.state
        cv.delete("all")
        rem, prog, head, sub = self.numbers()
        st = self.status(rem)
        col = DOT[st]
        Wd, Hd = CARD_W, CARD_H
        # layered body: shadow, card, header band, accent line
        rounded(cv, 4, 6, Wd - 1, Hd - 1, 20, fill=C["shadow"], outline="")
        rounded(cv, 1, 1, Wd - 4, Hd - 5, 20, fill=C["bg"], outline=C["line"], width=1)
        rounded(cv, 2, 2, Wd - 5, 48, 19, fill=C["head"], outline="")
        cv.create_rectangle(2, 32, Wd - 5, 48, fill=C["head"], outline="")
        cv.create_line(2, 48, Wd - 5, 48, fill=C["line"])
        rounded(cv, 22, 1, Wd - 26, 4, 2, fill=col, outline="")
        # header: dot · subject ................. state pill · ✕
        cv.create_oval(16, 19, 26, 29, fill=col, outline="")
        title = (s.get("label") or "Focus") if (self.ok and s) else "Dream Routine"
        cv.create_text(34, 24, text=title, anchor="w", fill=C["fg"], font=self.f_title)
        pill_w = self.f_small.measure(head) + 20
        px1 = Wd - 72
        rounded(cv, px1 - pill_w, 13, px1, 35, 11, fill=C["bg"], outline=col)
        cv.create_text(px1 - pill_w / 2, 24, text=head, fill=col, font=self.f_small)
        xh = self.btn_hover == "close"
        cv.create_oval(Wd - 37, 11, Wd - 13, 35, fill=C["ghost_h"] if xh else C["head"], outline="")
        cv.create_text(Wd - 25, 23, text="✕", fill=C["fg"] if xh else C["mut"], font=self.f_small)
        hits = [(Wd - 37, 11, Wd - 13, 35, "close")]
        oh = self.btn_hover == "open"  # ↗ open the app on the Focus page
        ob = BTN["open"][1 if oh else 0]
        cv.create_oval(Wd - 65, 11, Wd - 41, 35, fill=ob[0], outline=ob[2])
        cv.create_text(Wd - 53, 23, text="↗", fill=ob[3], font=self.f_btn)
        hits.append((Wd - 65, 11, Wd - 41, 35, "open"))
        # time + status line
        cv.create_text(16, 76, text=mmss(rem) if rem is not None else "--:--", anchor="w", fill=C["fg"], font=self.f_time)
        cv.create_text(Wd - 18, 70, text=f"{round(prog * 100)}%" if prog > 0 else "", anchor="e", fill=C["mut"], font=self.f_state)
        cv.create_text(Wd - 18, 88, text="left" if prog > 0 and st != "none" else "", anchor="e", fill=C["dim"], font=self.f_small)
        cv.create_text(17, 104, text=sub, anchor="w", fill=C["mut"], font=self.f_small)
        # progress bar
        rounded(cv, 16, 116, Wd - 20, 122, 3, fill=C["track"], outline="")
        if prog > 0:
            rounded(cv, 16, 116, max(22, 16 + (Wd - 36) * min(1, prog)), 122, 3, fill=col, outline="")
        # buttons (shadowed pills, lift on hover)
        btns = self.buttons()
        x, y = 16, 134
        for text, cmd, primary in btns:
            bw = self.f_btn.measure(text) + 22
            hov = self.btn_hover == cmd
            top, bot, border, fg = BTN.get(self.style_key(cmd), BTN["pause"])[1 if hov else 0]
            lift = 1 if hov else 0
            img = pill_image(int(bw), 28, top, bot, border, C["bg"], shade(self.style_key(cmd)))
            cv.create_image(x, y - lift, image=img, anchor="nw")
            cv.create_text(x + bw / 2, y + 14 - lift, text=text, fill=fg, font=self.f_btn)
            hits.append((x, y - 4, x + bw, y + 32, cmd))
            x += bw + 8
        if not btns:
            cv.create_text(16, y + 14, text="Open Dream Routine to start a session", anchor="w", fill=C["mut"], font=self.f_small)
        # 📚 today's study vs the day's goal
        tm, gm = s.get("today_min"), s.get("goal_min")
        if self.ok and tm is not None and gm:
            done = tm >= gm
            label = f"📚 Today {tm // 60}h {tm % 60:02d}m / {gm / 60:g}h goal" + ("  ✅" if done else "")
            cv.create_text(16, 182, text=label, anchor="w", fill=DOT["break"] if done else C["mut"], font=self.f_small)
            bx0 = 16 + self.f_small.measure(label) + 12
            rounded(cv, bx0, 179, Wd - 20, 185, 3, fill=C["track"], outline="")
            frac = min(1.0, tm / gm)
            if frac > 0:
                rounded(cv, bx0, 179, max(bx0 + 6, bx0 + (Wd - 20 - bx0) * frac), 185, 3, fill=DOT["break"] if done else "#7d7bff", outline="")
        self.hits = hits
        if gen is not None:
            self.root.after(250, lambda: self.draw_card(gen=gen))

    # ---------- styled right-click menu ----------
    def menu_items(self):
        s = self.state
        items = []
        if self.ok and s:
            if not s.get("active"):
                items.append(("▶", "Start focus", "start"))
            elif s.get("waiting"):
                items.append(("▶", "Start next", "go"))
            elif s.get("running"):
                items.append(("⏸", "Pause", "pause"))
            else:
                items.append(("▶", "Resume", "resume"))
            if self.is_break():
                items.append(("⏭", "Skip break", "skip"))
            elif s.get("active") and s.get("mode") == "timer":
                items += [("＋", "1 more minute", "ext1"), ("＋", "2 more minutes", "ext2"), ("＋", "5 more minutes", "ext5"), ("＋", "10 more minutes", "ext10"),
                          ("⏭", "Finish early → next step", "skip") if s.get("phase") in ("work", "rev") else ("⏭", "Skip", "skip"),
                          ("💥", "I got distracted", "distract")]
        items += [("↗", "Open the Focus page", "open"), ("▤", "Show details", "details"),
                  ("◷", "Hide the time under the clock" if self.mode == "time" else "Show the time under the clock", "mode"),
                  ("—", "", None), ("✕", "Turn the bubble off", "hide")]
        return items

    def toggle_menu(self):
        if self.menu:
            return self.close_menu()
        items = self.menu_items()
        mh = 16 + sum(10 if cmd is None else 34 for _, _, cmd in items)
        self.menu, self.mcv = popup_window(self.root, 236, mh)
        self.mgen += 1
        self.mitems, self.menu_hover = items, None
        self.mcv.bind("<Motion>", self.menu_motion)
        self.mcv.bind("<Leave>", lambda e: (self.menu_motion(None), self.root.after(900, lambda g=self.mgen: self.menu_auto_close(g))))
        self.mcv.bind("<Button-1>", self.menu_click)
        self.place(self.menu, 236, mh, below=True)
        self.draw_menu()

    def menu_auto_close(self, gen):
        if self.menu and gen == self.mgen and self.menu_hover is None:
            self.close_menu()

    def close_menu(self):
        if self.menu:
            self.menu.destroy()
            self.menu = None

    def menu_rows(self):
        y, rows = 8, []
        for icon, label, cmd in self.mitems:
            h = 10 if cmd is None else 34
            rows.append((y, y + h, icon, label, cmd))
            y += h
        return rows

    def menu_motion(self, e):
        hit = None
        if e is not None:
            for y0, y1, _, _, cmd in self.menu_rows():
                if cmd and y0 <= e.y < y1:
                    hit = cmd
        if hit != self.menu_hover:
            self.menu_hover = hit
            self.mcv.config(cursor="hand2" if hit else "")
            self.draw_menu()

    def menu_click(self, e):
        for y0, y1, _, _, cmd in self.menu_rows():
            if cmd and y0 <= e.y < y1:
                self.close_menu()
                if cmd == "hide":
                    return self.hide()
                if cmd == "open":
                    return self.open_app()
                if cmd == "details":
                    return None if self.card else self.toggle_card()
                if cmd == "mode":
                    self.mode = "icon" if self.mode == "time" else "time"
                    try:
                        with open(MODE_FILE, "w", encoding="utf-8") as f:
                            f.write(self.mode)
                    except OSError:
                        pass
                    return None
                return self.send(cmd)

    def draw_menu(self):
        cv = self.mcv
        cv.delete("all")
        mw, mh = 236, int(cv.cget("height"))
        rounded(cv, 4, 6, mw - 1, mh - 1, 16, fill=C["shadow"], outline="")
        rounded(cv, 1, 1, mw - 4, mh - 5, 16, fill=C["bg"], outline=C["line"])
        for y0, y1, icon, label, cmd in self.menu_rows():
            if cmd is None:
                cv.create_line(14, (y0 + y1) / 2, mw - 18, (y0 + y1) / 2, fill=C["line"])
                continue
            hov = self.menu_hover == cmd
            if hov:
                rounded(cv, 7, y0 + 2, mw - 10, y1 - 2, 10, fill=C["acc"] if cmd != "hide" else "#5a2a3a", outline="")
            cv.create_text(26, (y0 + y1) / 2, text=icon, fill=C["fg"] if hov else C["mut"], font=self.f_menu)
            cv.create_text(46, (y0 + y1) / 2, text=label, anchor="w", fill=C["fg"], font=self.f_menu)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        Bubble().run()
    except Exception:
        import traceback
        log(traceback.format_exc())
