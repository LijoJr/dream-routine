"""🫧 Dream Routine desktop bubble — a borderless, always-on-top focus timer that floats over every app.

Started by the app (🫧 button on the floating timer) or by "Start Dream App.bat". Python standard library only (tkinter).
- Bubble: round, shows the time + a progress ring. Colour: purple = focus, grey = paused/ready, green = break, orange = last 5 min.
- Left-click: open / close the control pill (▶ ⏸ +5).  Drag: move it anywhere (position remembered).
- Right-click: menu (pause, resume, +5 min, start, hide).
The timer itself runs inside Dream Routine; this widget mirrors it (time is computed locally, so it stays smooth).
"""
import json
import os
import socket
import sys
import time
try:
    import tkinter as tk
except Exception as _e:  # Python installed without Tcl/Tk
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "widget.log"), "a", encoding="utf-8") as _f:
        _f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"tkinter missing: {_e} (reinstall Python with tcl/tk ticked)\n")
    sys.exit(1)
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"
TOKEN_FILE = os.path.join(APP_DIR, "config", "widget.token")
POS_FILE = os.path.join(APP_DIR, "config", "widget.pos")
KEY = "#010203"  # transparent colour (Windows)
SIZE = 72        # bubble size (px)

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
        self.open = False
        self.state, self.offset, self.ok = {}, 0.0, False
        self.cv = tk.Canvas(self.root, width=SIZE, height=SIZE, bg=KEY, highlightthickness=0, bd=0)
        self.cv.pack()
        self.place_saved()
        self.drag = None
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_move)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Button-3>", self.on_menu)
        self.menu = tk.Menu(self.root, tearoff=0)
        for label, cmd in (("▶  Start / next", "go"), ("⏸  Pause", "pause"), ("▶  Resume", "resume"), ("➕  5 more minutes", "ext5")):
            self.menu.add_command(label=label, command=lambda c=cmd: self.send(c))
        self.menu.add_separator()
        self.menu.add_command(label="✖  Hide bubble", command=self.root.destroy)
        self.poll()
        self.draw_loop()

    # ---------- position ----------
    def place_saved(self):
        x, y = self.root.winfo_screenwidth() - SIZE - 40, self.root.winfo_screenheight() - SIZE - 120
        try:
            with open(POS_FILE, encoding="utf-8") as f:
                p = json.load(f)
                x, y = int(p["x"]), int(p["y"])
        except Exception:
            pass
        self.root.geometry(f"+{x}+{y}")

    def save_pos(self):
        try:
            with open(POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": self.root.winfo_x(), "y": self.root.winfo_y()}, f)
        except OSError:
            pass

    # ---------- mouse ----------
    def on_press(self, e):
        self.drag = {"x": e.x_root, "y": e.y_root, "wx": self.root.winfo_x(), "wy": self.root.winfo_y(), "moved": False}

    def on_move(self, e):
        if not self.drag:
            return
        dx, dy = e.x_root - self.drag["x"], e.y_root - self.drag["y"]
        if abs(dx) + abs(dy) > 4:
            self.drag["moved"] = True
        if self.drag["moved"]:
            self.root.geometry(f"+{self.drag['wx'] + dx}+{self.drag['wy'] + dy}")

    def on_release(self, e):
        d, self.drag = self.drag, None
        if d and d["moved"]:
            return self.save_pos()
        if self.open:  # clicks on the pill's buttons
            for x0, x1, cmd in getattr(self, "hits", []):
                if x0 <= e.x <= x1 and e.y > SIZE * 0.55:
                    return self.send(cmd)
        self.open = not self.open
        self.resize()

    def on_menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def resize(self):
        w = SIZE * 3 if self.open else SIZE
        self.cv.config(width=w)
        self.draw()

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

    def numbers(self):
        s = self.state
        if not self.ok or not s:
            return None, 0, "Open Dream Routine"
        now = time.time() * 1000 + self.offset
        if s.get("mode") == "stopwatch":
            el = s.get("swAcc", 0) + ((now - s.get("swStart", 0)) / 1000 if s.get("running") else 0)
            return el, (el % 3600) / 3600, "Stopwatch"
        total = max(1, s.get("total", 1))
        if not s.get("active"):
            return total, 0, "Ready"
        rem = max(0, (s.get("endAt", 0) - now) / 1000) if s.get("running") else s.get("left", 0)
        brk = s.get("phase") in ("break", "long")
        lbl = "Break" if brk else f"{s.get('session', 1)}/{s.get('sessions', 1)}"
        return rem, 1 - rem / total, lbl

    # ---------- drawing ----------
    def colour(self, rem):
        s = self.state
        if not self.ok or not s or not s.get("active"):
            return "#5a5a6e"
        if s.get("phase") in ("break", "long"):
            return "#1f9d55"
        if s.get("waiting") or not s.get("running"):
            return "#6b6b80"
        if s.get("work") and rem is not None and rem <= 300 and s.get("mode") == "timer":
            return "#e8890c"
        return "#5b4bd6"

    def draw(self):
        cv, s = self.cv, self.state
        cv.delete("all")
        rem, prog, lbl = self.numbers()
        col = self.colour(rem)
        w = SIZE * 3 if self.open else SIZE
        if self.open:  # rounded pill behind the bubble
            r = SIZE / 2
            cv.create_oval(2, 2, SIZE - 2, SIZE - 2, fill="#1c1b33", outline="")
            cv.create_oval(w - SIZE + 2, 2, w - 2, SIZE - 2, fill="#1c1b33", outline="")
            cv.create_rectangle(r, 2, w - r, SIZE - 2, fill="#1c1b33", outline="")
        # bubble
        cv.create_oval(4, 4, SIZE - 4, SIZE - 4, fill=col, outline="")
        cv.create_oval(8, 8, SIZE - 8, SIZE - 8, outline="#8f87e8", width=1)
        if prog > 0:
            cv.create_arc(8, 8, SIZE - 8, SIZE - 8, start=90, extent=-359.9 * min(1, prog), style="arc", outline="#ffffff", width=3)
        icon = "☕" if s.get("phase") in ("break", "long") else ("⏸" if s.get("active") and not s.get("running") else "⏱")
        cv.create_text(SIZE / 2, SIZE * 0.30, text=icon, fill="#ffffff", font=("Segoe UI Emoji", 8))
        cv.create_text(SIZE / 2, SIZE * 0.53, text=mmss(rem) if rem is not None else "--:--", fill="#ffffff", font=("Segoe UI", 11, "bold"))
        cv.create_text(SIZE / 2, SIZE * 0.74, text=lbl[:10], fill="#e6e6f0", font=("Segoe UI", 7))
        self.hits = []
        if self.open:
            label = (s.get("label") or "Focus")[:16] if s else "Dream Routine"
            cv.create_text(SIZE + 10, SIZE * 0.28, text=label, anchor="w", fill="#ffffff", font=("Segoe UI", 9, "bold"))
            if not self.ok:
                cv.create_text(SIZE + 10, SIZE * 0.6, text="Open the app to start", anchor="w", fill="#bbbbcc", font=("Segoe UI", 9))
                return
            if not s.get("active"):
                btns = [("▶ Start", "start")]
            elif s.get("waiting"):
                btns = [("▶ Start next", "go")]
            elif s.get("running"):
                btns = [("⏸", "pause")] + ([("+5", "ext5")] if s.get("work") and s.get("mode") == "timer" else [])
            else:
                btns = [("▶", "resume")] + ([("+5", "ext5")] if s.get("work") and s.get("mode") == "timer" else [])
            x = SIZE + 8
            for text, cmd in btns:
                bw = 16 + 7 * len(text)
                cv.create_rectangle(x, SIZE * 0.5, x + bw, SIZE * 0.82, fill="#0a84ff" if cmd in ("start", "go", "resume") else "#3a3956", outline="")
                cv.create_text(x + bw / 2, SIZE * 0.66, text=text, fill="#ffffff", font=("Segoe UI", 9, "bold"))
                self.hits.append((x, x + bw, cmd))
                x += bw + 6

    def draw_loop(self):
        self.draw()
        self.root.after(250, self.draw_loop)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        Bubble().run()
    except Exception:
        import traceback
        with open(os.path.join(APP_DIR, "config", "widget.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
