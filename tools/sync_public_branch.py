#!/usr/bin/env python3
"""Build the clean PUBLIC branch from the private `main` branch.

The private repo (repo root = the whole Dream Routine folder) holds everything.
The public branch holds ONLY the app code from `Dream App/`, minus personal data,
with its own clean history (one new commit each time the app files change).
Safe to run any time; does nothing if public already matches.
"""
import os
import subprocess
import sys
import tempfile

APP = "Dream App"
PERSONAL = ["config/auth.json", "config/settings.json", "data", "inbox", "flashcards",
            "quizzes", "tips", "tools/push-log.txt", "_build", ".git-pre-move"]


def git(*args, env=None):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True,
                          env=env).stdout.strip()


def public_tree():
    fd, idx = tempfile.mkstemp(prefix="pubidx")
    os.close(fd)
    os.remove(idx)
    env = dict(os.environ, GIT_INDEX_FILE=idx)
    try:
        git("read-tree", f"main:{APP}", env=env)
        for p in PERSONAL:
            git("rm", "-r", "-q", "--cached", "--ignore-unmatch", p, env=env)
        blob = git("rev-parse", f"main:{APP}/.gitignore.public")
        git("rm", "-q", "--cached", "--ignore-unmatch", ".gitignore.public", env=env)
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},.gitignore", env=env)
        return git("write-tree", env=env)
    finally:
        if os.path.exists(idx):
            os.remove(idx)


def main():
    os.chdir(git("rev-parse", "--show-toplevel"))
    tree = public_tree()
    try:
        pub = git("rev-parse", "--verify", "-q", "public")
    except subprocess.CalledProcessError:
        pub = ""
    if pub and git("rev-parse", "public^{tree}") == tree:
        print("public branch already up to date")
        return 0
    msg = git("log", "-1", "--format=%s", "main", "--", APP) or "Dream Routine app update"
    commit = git("commit-tree", tree, *(["-p", pub] if pub else []), "-m", msg)
    git("update-ref", "refs/heads/public", commit)
    print(f"public branch updated: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
