# 🌙 Dream Routine

A private, offline **study + routine dashboard** that runs on your own PC. Everything is plain Markdown files you own — no cloud, no account, no tracking.

## ✨ Features
- ⏱️ **Focus timer** (Pomodoro + stopwatch), labels, distraction counter; breaks never auto-start; popup + Windows notifications
- 📊 **Statistics**: history with charts, by-label breakdown, peak focus hour, streaks
- 🃏 **Flashcards** (Leitner spaced repetition) and 🧠 **MCQ quizzes** with a permanent wrong-answer bank
- 🧪 **Labs** with FINDINGS, 🚩 **Mistakes** tracker (Open → Closed), 📝 **Notes** reader/editor with a ❓ gap list
- 📅 Routine schedule alerts, 🧭 plan / 💰 money pages as collapsible, searchable cards with 📄 PDF export
- 🤖 **Assistant** (optional): ask questions or fix small bugs inside the app through your own [Claude Code](https://code.claude.com) install; read-only unless you choose Fix. Files it reads are sent to Anthropic under your account
- 🎨 macOS-style glass UI, light/dark/auto, local sign-in (salted PBKDF2)

## ▶️ Quick start (Windows)
1. Install **Python 3.10+** from python.org — tick **"Add python.exe to PATH"**. No `pip install` needed (standard library only).
2. Make a folder for your data, e.g. `Documents\My Routine\`, and clone this repo **inside it as `Dream App`**:
   ```
   cd "%USERPROFILE%\Documents\My Routine"
   git clone https://github.com/<owner>/dream-routine.git "Dream App"
   ```
3. Double-click **`Dream App\tools\launcher.pyw`** once → it starts the app (no console window), opens it at http://localhost:8788 as an app window, and adds a **Dream Routine** shortcut to your Desktop and Start menu. After that, just search **Dream** in the Start menu.
4. First run: starter templates are copied into your folder automatically, then create your local account.
5. Open ⚙️ **Settings** → set your name, study targets, exam countdowns and reminders.

On macOS/Linux: `python3 dreamapp.py`, then open http://localhost:8788.

## 🗂️ Your data
```
My Routine/
├── 03-Daily-Routine.md   ← schedule table drives the alerts (keep the | P | HH:MM–HH:MM | Block | format)
├── 04-90-Day-Plan.md  05-Money-Plan.md  06-Weekly-Log.md  07-Study-Protocol.md
├── notes/   labs/        ← notes and hands-on labs (labs/MISTAKES.md = gap tracker)
└── Dream App/            ← this repo
    ├── flashcards/*.md   (## Q: / A:)      quizzes/*.md   (## Q1. … / - [x] correct)
    └── config/settings.json · data/sessions.json   ← created on first run, never committed
```
Edit any Markdown file in your editor of choice — the app picks up changes within seconds.

## 🔒 Privacy
Runs only on `127.0.0.1`. `config/auth.json`, `config/settings.json`, `data/`, `inbox/`, `flashcards/`, `quizzes/` are in `.gitignore`, so your personal data never lands in Git.

## 📜 Changelog
See [CHANGELOG.md](CHANGELOG.md).
