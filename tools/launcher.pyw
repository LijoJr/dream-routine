"""Dream Routine — app launcher (no console window).

Open it from the "Dream Routine" shortcut (Start menu / Desktop). It lives in tools/ so Windows search shows the app, not a Python file:
  1. starts the app server in the background — no black window
  2. waits until it is really answering (no more "localhost refused to connect")
  3. opens Dream Routine as its own app window (Microsoft Edge app mode, with the app icon)
  4. pushes new versions to GitHub in the background (tools/auto_push.bat), silently
The server stops by itself ~10 minutes after the last Dream Routine window is closed.
Server messages go to config/server.log.
"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # this file lives in Dream App/tools/
PORT = 8788
URL = f"http://localhost:{PORT}"
NO_WINDOW, DETACHED = 0x08000000, 0x00000008
IDLE_MIN = "10"


def log(msg):
    try:
        with open(os.path.join(APP, "config", "server.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} launcher: {msg}\n")
    except OSError:
        pass


def pythonw():
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return w if os.path.exists(w) else exe


def version():
    """None = nothing listening; else the running server's /api/version answer."""
    try:
        socket.create_connection(("127.0.0.1", PORT), 0.3).close()
    except OSError:
        return None
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/version", headers={"Host": f"localhost:{PORT}"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2) as r:
            return json.loads(r.read().decode())
    except Exception:
        return {"version": "old", "update": True}  # an old copy without /api/version → replace it


def start_server():
    env = dict(os.environ, DREAM_IDLE_EXIT=IDLE_MIN)
    flags = NO_WINDOW | DETACHED if os.name == "nt" else 0
    subprocess.Popen([pythonw(), os.path.join(APP, "dreamapp.py")], cwd=APP, env=env, creationflags=flags, close_fds=True)
    log("server starting")


def find_edge():
    for c in [shutil.which("msedge"),
              os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe")]:
        if c and os.path.exists(c):
            return c
    return None


def open_window():
    edge = find_edge()
    if edge:
        subprocess.Popen([edge, f"--app={URL}", "--window-size=1380,900"], close_fds=True)
    else:
        import webbrowser
        webbrowser.open(URL)


def push_in_background():
    bat = os.path.join(APP, "tools", "auto_push.bat")
    if os.name == "nt" and os.path.exists(bat):
        subprocess.Popen(["cmd", "/c", bat], cwd=APP, creationflags=NO_WINDOW, close_fds=True)


def make_shortcuts():
    """Once per version: 'Dream Routine' on the Desktop and in the Start menu, with the app icon.
    The icon is copied to %LOCALAPPDATA%\\DreamRoutine (OneDrive files can be cloud-only, so Windows would show a Python icon)."""
    marker = os.path.join(APP, "config", ".shortcuts-v2")
    if os.name != "nt" or os.path.exists(marker):
        return
    me = os.path.abspath(__file__)
    icon = os.path.join(APP, "assets", "dream.ico")
    local = os.path.join(os.environ.get("LOCALAPPDATA", APP), "DreamRoutine")
    try:
        os.makedirs(local, exist_ok=True)
        shutil.copyfile(icon, os.path.join(local, "dream.ico"))
        icon = os.path.join(local, "dream.ico")
    except OSError as e:
        log(f"icon copy failed: {e}")
    ps = ("$s=New-Object -ComObject WScript.Shell;"
          "foreach($d in @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'))){"
          "$p=(Join-Path $d 'Dream Routine.lnk');if(Test-Path $p){Remove-Item $p -Force};"
          "$l=$s.CreateShortcut($p);"
          f"$l.TargetPath='{pythonw()}';$l.Arguments='\"{me}\"';$l.WorkingDirectory='{APP}';"
          f"$l.IconLocation='{icon},0';$l.Description='Dream Routine';$l.Save()}}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        if r.returncode:
            return log(f"shortcuts failed: {r.stderr[-300:]}")
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        open(marker, "w").write(time.strftime("%Y-%m-%d"))
        log("shortcuts created v2 (Desktop + Start menu, local icon)")
    except Exception as e:
        log(f"shortcuts failed: {e}")


class Splash:
    """Small 'Starting…' card while the server boots (skipped if tkinter is missing)."""
    def __init__(self):
        self.root = None
        try:
            import tkinter as tk
            r = tk.Tk()
            r.overrideredirect(True)
            r.attributes("-topmost", True)
            w, h = 320, 120
            r.geometry(f"{w}x{h}+{(r.winfo_screenwidth() - w) // 2}+{(r.winfo_screenheight() - h) // 2}")
            c = tk.Canvas(r, width=w, height=h, bg="#1b1a33", highlightthickness=0)
            c.pack()
            try:
                self.img = tk.PhotoImage(file=os.path.join(APP, "assets", "icon-256.png")).subsample(4, 4)
                c.create_image(48, 60, image=self.img)
            except Exception:
                pass
            c.create_text(96, 48, text="Dream Routine", anchor="w", fill="#ffffff", font=("Segoe UI Semibold", 15))
            self.t = c.create_text(96, 76, text="Starting…", anchor="w", fill="#a9a6cf", font=("Segoe UI", 10))
            self.c, self.root = c, r
            r.update()
        except Exception:
            self.root = None

    def say(self, text):
        if self.root:
            self.c.itemconfig(self.t, text=text)
            self.root.update()

    def close(self):
        if self.root:
            self.root.destroy()


def bring_front(page=""):
    """A notification was clicked: show the existing Dream Routine window instead of opening a second one."""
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
                if "Dream Routine" in buf.value and "Focus timer" not in buf.value:
                    found.append(hwnd)
            return True
        u.EnumWindows(proto(each), 0)
        for hwnd in found[:1]:
            if u.IsIconic(hwnd):
                u.ShowWindow(hwnd, 9)
            u.keybd_event(0x12, 0, 0, 0)
            u.keybd_event(0x12, 0, 2, 0)
            u.SetForegroundWindow(hwnd)
        if page == "focus":  # ask the open app to switch to the Focus page
            tok = open(os.path.join(APP, "config", "widget.token"), encoding="utf-8").read().strip()
            req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/widget/cmd", data=b'{"cmd": "focuspage"}', method="POST",
                                         headers={"Content-Type": "application/json", "X-Widget-Token": tok, "Host": f"localhost:{PORT}"})
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2).read()
        return bool(found)
    except Exception as e:
        log(f"bring to front failed: {e}")
        return False


def main():
    if "--boot" in sys.argv:  # Windows sign-in (Startup folder): just make sure the server is running, no window
        if version() is None:
            start_server()
            log("started at Windows sign-in")
        return
    if "--focus" in sys.argv:  # opened from a notification (dreamroutine:<page>)
        page = (sys.argv[-1].split(":", 1)[-1].strip("/") if sys.argv[-1].startswith("dreamroutine:") else "")
        v = version()
        if v and v.get("window") and not v.get("update") and bring_front(page):
            return
    v = version()
    if v and v.get("window") and not v.get("update") and bring_front():  # already open → show it, never a second window
        push_in_background()
        return
    splash = None
    if v is None or v.get("update"):
        splash = Splash()
        start_server()  # a newer copy replaces an old one by itself
        for i in range(100):  # up to ~25 s
            time.sleep(0.25)
            v2 = version()
            if v2 is not None and not v2.get("update"):
                break
            if i == 20:
                splash.say("Still starting… (first start can take a few seconds)")
        else:
            splash.close()
            log("server did not answer in 25 s")
            try:
                import tkinter.messagebox as mb
                mb.showerror("Dream Routine", "The app server did not start.\n\nSee Dream App/config/server.log for the reason.")
            except Exception:
                pass
            return
        splash.say("Opening…")
    open_window()
    if splash:
        time.sleep(0.6)
        splash.close()
    push_in_background()
    make_shortcuts()


if __name__ == "__main__":
    main()
