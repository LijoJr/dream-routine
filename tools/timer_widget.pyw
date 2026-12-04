"""🫧 Dream Routine desktop bubble — a floating alarm-clock icon that sits on top of every app.

Started by the app (🫧 button) and re-opened automatically with it. Python standard library only (tkinter).
- Idle: just the icon, gently bobbing up and down; it brightens and lifts when you hover over it.
  A small dot shows the timer state: purple = focusing, green = break, orange = last 5 min, grey = paused.
- Tap: a small card opens with the details (subject, time, session, progress, ▶ ⏸ +5). Tap the icon again to close it.
- Drag: move it anywhere (position remembered). Right-click: menu (pause, resume, +5 min, hide).
The timer itself runs inside Dream Routine; this widget mirrors it (time is computed locally, so it stays smooth).
"""
import json
import math
import os
import socket
import sys
import time
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(APP_DIR, "config", "widget.log")


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


try:
    import tkinter as tk
except Exception as _e:  # Python installed without Tcl/Tk
    log(f"tkinter missing: {_e} (reinstall Python with tcl/tk ticked)")
    sys.exit(1)

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"
TOKEN_FILE = os.path.join(APP_DIR, "config", "widget.token")
POS_FILE = os.path.join(APP_DIR, "config", "widget.pos")
HERE = os.path.dirname(os.path.abspath(__file__))
KEY = "#010203"          # fully transparent colour (Windows)
ICON = 60                # icon size (px), matches tools/clock.png
PAD = 6                  # room for the bob + hover lift
W, H = ICON + 2 * PAD, ICON + 2 * PAD
CARD_W, CARD_H = 250, 156
BG, FG, MUTED = "#1c1b33", "#ffffff", "#a9a7c7"

# ---- single instance: a tiny local socket acts as a lock ----
_lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    _lock.bind(("127.0.0.1", 8790))
except OSError:
    sys.exit(0)

try:  # crisp text on high-DPI screens
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass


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


class Bubble:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.wm_attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        self.root.configure(bg=KEY)
        self.cv = tk.Canvas(self.root, width=W, height=H, bg=KEY, highlightthickness=0, bd=0, cursor="hand2")
        self.cv.pack()
        try:
            self.img = tk.PhotoImage(file=os.path.join(HERE, "clock.png"))
            self.img_hover = tk.PhotoImage(file=os.path.join(HERE, "clock_hover.png"))
        except tk.TclError:
            self.img = self.img_hover = None
        self.state, self.offset, self.ok = {}, 0.0, False
        self.hover, self.drag, self.card, self.t0 = False, None, None, time.time()
        self.bx, self.by = self.saved_pos()
        self.root.geometry(f"{W}x{H}+{self.bx}+{self.by}")
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_move)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Enter>", lambda e: self.set_hover(True))
        self.cv.bind("<Leave>", lambda e: self.set_hover(False))
        self.cv.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.menu = tk.Menu(self.root, tearoff=0)
        for label, cmd in (("▶  Start / next", "go"), ("⏸  Pause", "pause"), ("▶  Resume", "resume"), ("➕  5 more minutes", "ext5")):
            self.menu.add_command(label=label, command=lambda c=cmd: self.send(c))
        self.menu.add_separator()
        self.menu.add_command(label="✖  Hide the clock", command=self.root.destroy)
        self.draw_icon()
        self.poll()
        self.animate()

    # ---------- position ----------
    def saved_pos(self):
        x, y = self.root.winfo_screenwidth() - W - 40, self.root.winfo_screenheight() - H - 120
        try:
            with open(POS_FILE, encoding="utf-8") as f:
                p = json.load(f)
                x, y = int(p["x"]), int(p["y"])
        except Exception:
            pass
        return x, y

    def save_pos(self):
        try:
            with open(POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": self.bx, "y": self.by}, f)
        except OSError:
            pass

    # ---------- floating animation: slow up/down bob, lifts a little on hover ----------
    def animate(self):
        if not self.drag:
            bob = 0 if self.card else round(3 * math.sin((time.time() - self.t0) * 2 * math.pi / 3.2))
            lift = -2 if self.hover else 0
            self.root.geometry(f"+{self.bx}+{self.by + bob + lift}")
        self.root.after(40, self.animate)

    def set_hover(self, on):
        self.hover = on
        self.draw_icon()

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
            self.root.geometry(f"+{self.bx}+{self.by}")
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
        self.draw_icon()
        self.root.after(1000, self.poll)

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
        if s.get("phase") in ("break", "long"):
            lbl = "Long break" if s.get("phase") == "long" else "Break"
        else:
            lbl = f"Session {s.get('session', 1)} of {s.get('sessions', 1)}"
        if s.get("waiting"):
            lbl += " · waiting for you"
        elif not s.get("running"):
            lbl += " · paused"
        return rem, 1 - rem / total, lbl

    def colour(self, rem):
        s = self.state
        if not self.ok or not s or not s.get("active"):
            return None
        if s.get("phase") in ("break", "long"):
            return "#30d158"
        if s.get("waiting") or not s.get("running"):
            return "#8e8e9e"
        if s.get("work") and s.get("mode") == "timer" and rem is not None and rem <= 300:
            return "#ff9f0a"
        return "#5e5ce6"

    # ---------- the icon ----------
    def draw_icon(self):
        cv = self.cv
        cv.delete("all")
        img = self.img_hover if self.hover else self.img
        if img:
            cv.create_image(W / 2, H / 2, image=img)
        else:  # fallback if the PNGs are missing
            rounded(cv, PAD, PAD, W - PAD, H - PAD, 16, fill="#dcd9fb")
            cv.create_text(W / 2, H / 2, text="⏰", font=("Segoe UI Emoji", 20))
        rem, _, _ = self.numbers()
        col = self.colour(rem)
        if col:  # small status dot, top-right
            cv.create_oval(W - PAD - 15, PAD - 1, W - PAD + 1, PAD + 15, fill="#ffffff", outline="")
            cv.create_oval(W - PAD - 12, PAD + 2, W - PAD - 2, PAD + 12, fill=col, outline="")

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
        self.place_card()
        self.draw_card()

    def place_card(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = self.bx - CARD_W - 8 if self.bx + W + CARD_W + 8 > sw else self.bx + W + 8
        y = min(max(8, self.by + H / 2 - CARD_H / 2), sh - CARD_H - 48)
        self.card.geometry(f"{CARD_W}x{CARD_H}+{int(x)}+{int(y)}")

    def draw_card(self):
        if not self.card:
            return
        cv, s = self.ccv, self.state
        cv.delete("all")
        rem, prog, lbl = self.numbers()
        col = self.colour(rem) or "#5e5ce6"
        rounded(cv, 1, 1, CARD_W - 1, CARD_H - 1, 18, fill=BG, outline=col, width=2)
        title = (s.get("label") or "Focus") if (self.ok and s) else "Dream Routine"
        cv.create_text(16, 20, text=title, anchor="w", fill=FG, font=("Segoe UI", 10, "bold"))
        x0 = cv.create_text(CARD_W - 16, 20, text="✕", anchor="e", fill=MUTED, font=("Segoe UI", 10))
        cv.tag_bind(x0, "<Button-1>", lambda e: self.toggle_card())
        cv.create_text(16, 52, text=mmss(rem) if rem is not None else "--:--", anchor="w", fill=FG, font=("Segoe UI", 20, "bold"))
        cv.create_text(16, 80, text=lbl, anchor="w", fill=MUTED, font=("Segoe UI", 8))
        cv.create_rectangle(16, 94, CARD_W - 16, 98, fill="#34334f", outline="")
        if prog > 0:
            cv.create_rectangle(16, 94, 16 + (CARD_W - 32) * min(1, prog), 98, fill=col, outline="")
        if not self.ok:
            cv.create_text(16, 124, text="Open Dream Routine to start a session", anchor="w", fill=MUTED, font=("Segoe UI", 8))
        else:
            work = s.get("work") and s.get("mode") == "timer"
            if not s.get("active"):
                btns = [("▶  Start", "start", True)]
            elif s.get("waiting"):
                btns = [("▶  Start next", "go", True)]
            elif s.get("running"):
                btns = [("⏸  Pause", "pause", False)] + ([("+5 min", "ext5", False)] if work else [])
            else:
                btns = [("▶  Resume", "resume", True)] + ([("+5 min", "ext5", False)] if work else [])
            x = 16
            for text, cmd, primary in btns:
                bw = 20 + 7 * len(text)
                r = rounded(cv, x, 110, x + bw, 138, 10, fill="#0a84ff" if primary else "#3a3956", outline="")
                t = cv.create_text(x + bw / 2, 124, text=text, fill=FG, font=("Segoe UI", 9, "bold"))
                for item in (r, t):
                    cv.tag_bind(item, "<Button-1>", lambda e, c=cmd: self.send(c))
                    cv.tag_bind(item, "<Enter>", lambda e: cv.config(cursor="hand2"))
                    cv.tag_bind(item, "<Leave>", lambda e: cv.config(cursor=""))
                x += bw + 8
        self.root.after(250, self.draw_card)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        Bubble().run()
    except Exception:
        import traceback
        log(traceback.format_exc())
