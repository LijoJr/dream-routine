"""One-time bridge (Dec 7): the launcher moved to tools/launcher.pyw so Windows search shows the app, not this
Python file. The old shortcut still points here, so this runs the launcher (which rebuilds the shortcuts with
the right icon) and then deletes itself."""
import os, runpy, sys

HERE = os.path.dirname(os.path.abspath(__file__))
target = os.path.join(HERE, "tools", "launcher.pyw")
sys.argv[0] = target
runpy.run_path(target, run_name="__main__")
if os.path.exists(os.path.join(HERE, "config", ".shortcuts-v2")):
    try:
        os.remove(os.path.abspath(__file__))
    except OSError:
        pass
