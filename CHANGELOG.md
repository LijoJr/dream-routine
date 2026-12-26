# Changelog

## v1.0.0 — 2026-11-25 (first versioned baseline)
Git history starts here; everything before was built Oct 11 – Nov 25, 2026 without version control.
- Core: Today dashboard, countdowns, log form → inbox, schedule alerts from `03-Daily-Routine.md`
- Focus: Engross-style timer + stopwatch, labels, distractions; breaks/sessions never auto-start (wait for a click)
- Notifications: in-app popup + Windows notification for session over / break over / schedule start
- Statistics: history with charts (by day/hour, by-label donut), work statistics, focus analysis
- Flashcards (Leitner, Due/All/Missed, shuffle), Quizzes + permanent per-course wrong-answer bank
- Labs with editable FINDINGS, Mistakes as cards (Open/Closed filters), Notes reader + editor with ❓ gap list
- Rich reader for plan/routine/money pages: collapsible sections, TOC chips, search, PDF print
- UI: macOS Sonoma-style glass theme, animated wallpaper, lock screen with clock, emoji headings, hover lift
- Local sign-in (PBKDF2), session cookies

## v1.0.1 — 2026-11-25
- fix: buttons that already start with a symbol (■ Stop & save, ‹ Prev, ＋ Add …) no longer get a second emoji in front

## v1.1.0 — 2026-11-25 (shareable public version)
- feat: `starter/` templates copied automatically on a fresh install (never overwrites existing files)
- feat: missing Markdown pages show a friendly "create this file" placeholder instead of an error
- chore: generic defaults (name, labels, milestones, reminders) — personal values live only in your own `config/settings.json`
- docs: public README with quick start; `Push to GitHub.bat` pushes to both the private and the public repo

## v1.1.1 — 2026-11-25
- docs: starter kit rewritten around one clear example (a "Cloud Fundamentals" exam): every page starts with "💡 What this page is for", plus example notes, flashcards, quiz, lab and mistakes

## v1.1.2 — 2026-11-25
- chore: `tools/sync_public_branch.py` keeps a clean `public` branch (same files as main, no private history); `Push to GitHub.bat` pushes main + tags to the private repo and `public` → `main` to the public repo

## v1.2.0 — 2026-11-25
- feat: automatic GitHub push — every app launch runs `tools/auto_push.bat` in the background (private: main + tags, public: clean branch); log in `tools/push-log.txt`

## v1.2.1 — 2026-11-25
- feat: `Create public repo (one time).bat` — installs GitHub CLI if needed, signs in once, creates the public repo and pushes both versions

## v2.0.0 — 2026-11-25
- feat: private repo becomes a full backup of the Dream Routine folder (sign-in file excluded); app moved under `Dream App/`
- feat: public repo is generated from the app code only (`tools/sync_public_branch.py`), clean history
- feat: every app launch snapshots changes, then pushes private + public automatically

## v2.1.0 — 2026-11-29
- feat: 💡 tips — a "Before you start" popup on every sign-in (one study rule, one habit tip, one money tip; 🔀 More), a rotating reminder card on the Focus page, and a tip inside every "session over" / "break over" popup
- feat: tips live in `tips/tips.md` (`## Section` + `- tip` lines, fully editable); starter includes a generic example

## v5.4.2 — 2026-12-26
- fix (his report): assistant chat layout — the message box took 340px and squeezed the chat; now one line that grows while typing, compact Send button, Ask/Fix on one line, solid background, 🧹 ✕ visible in the light theme
- fix: the 🚩 report comment box had the same oversized height
- test: 313 checks

## v5.4.1 — 2026-12-25
- feat (his ask): 🤖 the assistant bubble floats gently, drags anywhere in the app and stays where it's dropped; the chat opens beside it
- feat (his ask): a tap elsewhere closes the chat window; the conversation, draft and running answer stay until 🧹 new chat, sign-out or the app window is closed
- test: 312 checks

## v5.4.0 — 2026-12-24
- feat (his ask): 🤖 in-app assistant — a bubble at the bottom right that runs the Claude Code CLI installed on this PC (`bot.py`). 💬 Ask is read-only; 🛠️ Fix may edit only the app code, notes, flashcards, quizzes and tips
- safety: no shell; sign-in files and private tasks blocked; code changes are checked and put back automatically if broken; ↩️ Undo; hidden during timed quizzes and on the lock screen; on/off + model in Settings → App & bubble
- fix: the "update ready" banner compares the code itself, not just the file date
- test: 308 checks (stand-in CLI, no account or network used)

## v5.3.0 — 2026-12-24
- feat: ⏳ live countdown on Today: a milestone in its last 3 days shows "71h 59m 58s" and ticks every second (days only before that)
- feat: milestones have an optional start time (Settings → Milestones), so the countdown runs to the exam start, not midnight
- test: 281 checks

## v5.2.0 — 2026-12-22
- feat (his ask): 🖼️ Diagrams page — pictures from `notes/diagrams/<course>/`, grouped by topic with captions from `index.md`; topic chips, search, full-size viewer (‹ › arrow keys, zoom, 🚩 report) and 🙈 recall mode (captions hidden until you've explained the flow). Any picture dropped into the folder shows up under "Not sorted yet". Pictures live in notes/, so they never go to the public repo
- test: diagrams list, sign-in and path-safety checks

## v5.1.1 — 2026-12-19
- change (his ask): the floating mini timer inside the app (the pill over other pages) is OFF by default — the desktop bubble and the Focus page cover it. Settings → App & bubble → "⏱️ Floating mini timer inside the app" turns it back on
- test: 271 checks

## v5.1.0 — 2026-12-18
- feat: 📚 the bubble card shows today's study vs the day's goal — "📚 Today 1h 05m / 1.5h goal" with a small progress bar (purple, turns green ✅ when the goal is reached). Counts saved sessions + the session running right now; goal = Settings → Study targets for today (weekday / Sat / Sun)
- test: 269 checks

## v5.0.1 — 2026-12-16
- change (his ask): tidier chrome — settings live in Settings. Moved: 🙈/👁 privacy toggle → Settings → 🔒 Privacy (switch); 🔄 restart → Settings → 🔄 App (with the version number); the Light/Dark/Auto switch under the sidebar is gone (Settings → Appearance already has it). Stays where it is because it acts on what's on screen: 🚩 Report (top bar), 🫧 Bubble (Focus page), Sign out + sync status (sidebar); the "new version" banner still appears by itself
- test: 267 checks

## v5.0.0 — 2026-12-16
- fix: 💬 hover help showed an empty black box (the browser's native tooltip in the app window) — the app now draws its own readable tooltip (glass card, light/dark), for every element that has hover help
- feat: 🎧 focus sounds v2 — real sounds instead of synthetic ones: your own recordings dropped in `Dream App/sounds` (rain + birds, river, crickets, lofi… shown as 🎵 buttons), ➕ YouTube streams you paste (Lofi Girl radio built in; right-click to remove) in a small player, plus brown/white noise. Preview now lasts 15 s (was cut after half a second). Audio files stay out of Git
- feat: 🔒 privacy mode — on every start money amounts (₹ / Rs / INR / LPA / lakh) are hidden as •••, and on the Money page every big number; 🙈 Hidden / 👁 Shown in the top bar, Alt+click shows one value; `[[private: …]]` in any Markdown file hides that text too
- style: 🔘 one standard on/off switch for every setting (quiz Timed mode with ON/OFF label, App & bubble options, sounds "always"), role=switch for accessibility
- test: 265 checks

## v4.9.0 — 2026-12-16
- feat: ❓ "Mistakes & doubts" menu — tabs ❌ Mistakes | ❓ Doubts. Doubts come from the "My doubts" tables in your notes: course filter, 🟡 To revisit / ✅ Solved / ⏳ Waiting, the answer stays hidden until you tap "👁 Show the answer" (recall first), then "✅ Got it" or "🔁 Still unsure" (saved in data/doubts.json). ➕ New doubt adds a row to the note; Claude answers ⏳ rows next session
- feat: ➕ +1 and +2 minute buttons appear only in the last 5 minutes of a focus session (Focus page and the bubble card/menu)
- feat: 🎧 focus sounds on the Focus page — white, pink, brown noise, rain, ocean, fan, stream (generated live, no downloads), volume, plays while a focus session runs and pauses on breaks (or "always"); remembered
- feat: ⏱ timed quiz mode (switch on the Quiz page): each quiz gets a limit from its questions' difficulty — (easy)/(medium)/(hard) tags = 45 s / 75 s / 2 min per question, otherwise estimated from length, options and multi-answer; the clock can't be paused, time up = unanswered count as missed; time used goes into _results.md
- parked for after the exam (02 backlog): hover help on every control, privacy mode with 👁 toggle
- test: 254 checks

## v4.8.0 — 2026-12-16
- feat: 🎓 Quiz has two filter levels like Flashcards — first the course (📚 All · 🎓 AZ-700 · AZ-400 · …, taken from the file name, wrong-answer banks included), then the status (🎯 Focus first · 🆕 New · 🔴 · 🟡 · ✅ · 📋 All); counts follow the chosen course
- feat: 🏷️ hover any course code anywhere (chips, decks, mind map, labels) to see what it is — e.g. AZ-700 → "Designing and Implementing Microsoft Azure Networking Solutions → Azure Network Engineer Associate", CKA → "Certified Kubernetes Administrator"
- feat: 📌 the app remembers where you were: last page (also after a restart), quiz course + filter, flashcard deck / mode / shuffle and your position in All / Partly / Missed, selected mind map and note
- test: 240 checks

## v4.7.0 — 2026-12-15
- feat: 🚩 Report button in the top bar on every page — say what's wrong (❌ wrong answer · 🤔 unclear · ✏️ typo · 🕳️ missing · 🐞 bug · 💡 idea) with a comment. On a quiz question or flashcard it records exactly which one (file · Q number · the text). Saved to `inbox/reports.md`; Claude checks every open report each session, fixes the source and ticks it; the dialog shows your open and recently fixed reports
- test: 234 checks (+ report API + browser flow); load test now checks one-window latency (real use) separately from the 20-client stress number

## v4.6.0 — 2026-12-11
- fix: "localhost refused to connect" when Edge brought back an app window (after a restart/sleep, or Edge waking a sleeping window) while the app server wasn't running
  - new Settings → App & bubble → 🪟 "Start the background service when Windows starts" (on by default): a "Dream Routine (background)" shortcut in the Startup folder starts the server at sign-in, no window
  - the server never stops itself while any Dream Routine window exists (even an asleep one), and its idle clock resets after the PC wakes from sleep
- fix: the notification helper (PowerShell) could hang and print a long error into server.log; now it times out quietly
- test: 226 checks

## v4.5.0 — 2026-12-10
- fix: 🫧 bubble "juggling" between two times (e.g. 10:00 break vs 39:45 focus) — with two app windows open, BOTH pushed their timer to the bubble. Now one window owns the timer (ends phases, fires alerts, talks to the bubble); other windows just mirror it; if the owner closes, another takes over within 2.5 s
- fix: a slow "Start break" click + a second click skipped the break — timer buttons (app, popup, floater, bubble) accept one action per 0.7 s, and Skip is ignored in the first 2.5 s of a phase (tap again later if you really mean it); the bubble ignores clicks until the app has answered
- perf: bubble picks up the result of a click faster (re-checks at 0.25 / 0.6 / 1 s)
- test: 221 checks (+ double-click, window-ownership browser tests)

## v4.4.1 — 2026-12-09
- fix: with two app windows open, restarting in one now reloads the other too (it notices the new version on its next sync), so no window keeps running old page code. A window you're typing in waits until you finish

## v4.4.0 — 2026-12-09
- feat: ⚙️ Settings → "🖥️ App & bubble": 🫧 start the bubble with the app (on by default), choose the countdown-alert minutes (30/20/15/10/5/3/2/1), break 1-min alert on/off, alert chime on/off
- fix: 🫧 the bubble closes ~5 s after the last app window closes (was 90 s, with buttons that did nothing); a reload/restart doesn't close it
- fix: 🔔 the same notification twice — opening Dream Routine from the Start menu / a notification while it was already open started a second window, and both fired the alert. Now the open window is brought to the front, and an alert fires once across windows and reloads
- fix: 🖼️ blurry taskbar icon — the app now serves its icon in 16–512 px (favicon + manifest), so Windows doesn't upscale a tiny one
- feat: 🧠 quiz: ← Previous, 🤷 Don't know (counts as missed, shows the answer), "Skip for now →", question dots to jump around, Finish asks about unanswered ones; ← → keys
- style: the Focus "Comment / note" field now says what it's for: an optional session note saved with the session in Statistics
- test: 217 checks

## v4.3.0 — 2026-12-07
- feat: 🔔 notifications now come from **"Dream Routine"** with the moon icon instead of "localhost via Microsoft Edge": the app registers its name + icon for Windows notifications (current user only, no admin) and sends native Windows toasts
- feat: timer alerts are "reminder" toasts that stay on screen with **Open** / **Dismiss**; clicking any notification brings the open Dream Routine window to the front (Focus alerts open the Focus page) instead of opening a second window (`dreamroutine:` link → launcher `--focus`)
- feat: old timer toasts are removed from the notification centre when you start / skip the next phase
- fallback: off Windows (or if registration fails) the app keeps using Edge notifications
- test: 205 checks (+ toast XML, notify API, window detection)

## v4.2.0 — 2026-12-07
- feat: ✅ Today's agenda — a tick box on every step, a done count per block (⬜ 0/5 · 🟡 2/5 · ✅ 5/5), "✅ Mark all done", and a 📝 remark box per block (why it didn't happen, anything to remember). Saved to `data/agenda-checks.json`; Claude's 17:45 nudge reads it, reports it and carries unticked P1 steps into tomorrow
- feat: 🫧 the bubble closes by itself ~90 s after the last app window closes (the timer runs inside the app, so a bubble without the app would only show stale time); it comes back when you open the app
- note: schedule / timer notifications already come only from an open app window (minimised counts); nothing fires when the app is closed
- test: 198 checks (+ agenda ticks/remarks API + browser flow, bubble close signal)

## v4.1.1 — 2026-12-07
- chore: removed `Create public repo (one time).bat` and `Push to GitHub.bat` (pushing is automatic on every start), the old `.git-pre-move/` repo, Python caches and `_build/`
- docs: README quick start uses the launcher

## v4.1.0 — 2026-12-07
- feat: ⏰ countdown alerts — focus: 10, 5 and 1 minute left; break: 1 minute left. Each = ~2 s chime + popup + Windows notification (focus ones have ➕ +5 min) + 2 s bubble wiggle. Each fires once; +5/+10 re-arms them; opening the app late never fires stale ones
- style: 🫧 break buttons are green like the break state (⏸ Pause = deep green, ⏭ Skip break / ▶ Resume / ☕ Start break = bright green) with a green glow
- test: 187 checks

## v4.0.1 — 2026-12-07
- fix: Windows search showed "Dream Routine.pyw" (a Python file with the Python icon) — the launcher moved to `tools/launcher.pyw`, so search finds only the app shortcut
- fix: shortcut icon is copied to `%LOCALAPPDATA%\DreamRoutine\dream.ico` (OneDrive files can be cloud-only → Windows fell back to the Python icon); shortcuts are rebuilt once (v2)
- the old `Dream Routine.pyw` is a one-time bridge: it runs the new launcher, then deletes itself

## v4.0.0 — 2026-12-07 (a real app)
- feat: 🌙 `Dream Routine.pyw` launcher — no black server window, no .bat: starts the server hidden, shows a small "Starting…" card, opens the app window only when the server answers (fixes "localhost refused to connect" on start), pushes to GitHub silently
- feat: 🖼️ app icon (moon + focus ring) — `assets/dream.ico` / `icon-256.png`; used for the window/taskbar (favicon + web manifest) and the shortcuts
- feat: first run creates "Dream Routine" shortcuts on the Desktop and in the Start menu
- feat: the server stops by itself ~10 min after the last app window closes (and stops the bubble); messages go to `config/server.log`; 🔄 restart stays windowless
- change: `Start Dream App.bat` now just runs the launcher (kept so old habits still work)
- feat: ⏭ Finish early — work done before the timer? End the session now: the real minutes are saved and the break (or revision) is ready. Focus page button, bubble card "⏭ Done", bubble menu
- feat: 📝 Revision after each session (Focus → timer settings, minutes, 0 = off): after a session a revision phase waits for your click, then the break; ⏭ to skip; revision minutes are saved as a session with the note "📝 revision"
- style: bubble card 380 px so ⏸ · +5 min · +10 min · ⏭ Done fit
- test: 177 checks (+launcher, idle shutdown, icon/manifest/version, revision setting, finish-early + revision browser flows)

## v3.8.0 — 2026-12-06
- feat: ⏳ last-5-minutes alert = ~2 s chime + popup + Windows notification ("➕ +5 min" button); the bubble wiggles for 2 s (fires again after +5 / +10)
- fix: a false "Break over" alert after the next session had already started — a second app window (or a stale in-memory timer) still thought the break was running. Timer is now synced across windows, re-checked before any alert, and starting/skipping closes old timer popups + Windows notifications
- feat: 💥 "Hit me when distracted" shows a rotating quote card (a different one every tap, from tips.md "## 💥 When distracted" or a built-in list); Windows notification if the app is hidden; also in the bubble's right-click menu ("💥 I got distracted")
- test: 🖥️ real-browser tests (tests/ui_test.js, jsdom) for break/session alerts, the stale-break bug, cross-window sync, the 5-min alert, quotes and bubble commands — 156 checks total

## v3.7.0 — 2026-12-06 (tested release)
- test: 🧪 `tests/run_all.py` (+ `tests/Run tests.bat`) — 138 checks on a temporary copy: unit, API, security, concurrency, bubble logic, load, stress, 45 s soak, frontend, brute force, restart. Report in `tests/TEST-REPORT.md`
- fix (security): `/api/file` could be tricked into serving locked files with paths like `Dream App/./config/auth.json` or `notes/../…` — now resolved to the real path first and blocked (config/, tasks/private.md, solutions)
- fix (security): `/api/save` accepted `notes/../<any>.md`, so a crafted request could overwrite any Markdown file in the folder — paths are normalised, only notes/*.md and FINDINGS.md
- fix (security): DNS-rebinding guard — requests must be addressed to localhost/127.0.0.1 on the app's port
- fix (data loss): parallel saves overwrote each other (60 parallel flashcard grades kept 2; focus minutes 1/60; sessions 0/60). File-changing requests now run one at a time
- fix (stability): connections were reset under bursts (listen backlog 5 → 128); 150-client burst: 1.6 % errors → 0, /api/sync ~6× faster (folder fingerprint cached 0.5 s)
- fix: 🫧 many clicks → one launch (server lock + 10 s debounce + app-side guard); clicking while the bubble runs just opens its card; old log errors are no longer shown as "could not start"
- style: 🫧 card buttons are now anti-aliased images (smooth round edges, gradient, glossy top, soft shadow) instead of jagged canvas shapes; pre-rendered in the background so the card opens instantly

## v3.6.1 — 2026-12-06
- fix: 🫧 "HTTP Error 403" — an old app server was still running next to the new one (on Windows two servers could share port 8788, so the old one answered with an old bubble token). Every normal start now stops other copies first, the port is opened exclusively, and the server that launches the bubble rewrites the token file
- fix: the bubble log explains a 403 (token mismatch) instead of a bare error

## v3.6.0 — 2026-12-06
- feat: 🔄 restart in place — 🔄 button next to "Sign out" (bottom-left) restarts the app server and reloads the window: latest code loads, you stay signed in, the bubble keeps working, and it also snapshots + pushes to GitHub like a normal start
- feat: 🆕 update banner — when `dreamapp.py` changes on disk (e.g. Claude ships a fix), a banner offers "🔄 Restart now"
- fix: 👆 "Sign in with fingerprint" is always on the lock screen; before setup it explains where to set it up (Settings → 👆 Fingerprint sign-in)
- style (his ask): bubble card buttons redesigned — soft gradient pills with a thin border and glossy top edge: ▶ Resume/Start = lavender gradient with a glow, ⏸ indigo, ⏭ violet, +5 min = warm amber tint, +10 min = coral tint, ↗ = quiet outlined circle; hover brightens and lifts. No more boxed ⏩ symbols

## v3.5.0 — 2026-12-06
- feat: 👆 fingerprint sign-in with Windows Hello (WebAuthn): set it up in Settings → "👆 Fingerprint sign-in" (confirm with your password), then tap "👆 Sign in with fingerprint" on the lock screen. Password still works as a backup
- security: only the credential's public key is stored (`config/webauthn.json`, git-ignored, not readable through the app); every sign-in checks a one-time challenge (2 min), the origin, the site hash, "user verified" flag, the signature (ES256 or RS256, verified in pure Python, no new installs) and the signature counter; failures count toward the 5-tries lockout
- note: works only when the app is opened at http://localhost:8788 (the Start shortcut already does)

## v3.4.0 — 2026-12-06
- fix: "Hide the clock" (now "✕ Turn the bubble off") = 🫧 Bubble: Off in the app — the app is told, the button flips to Off and the bubble no longer comes back on the next app start
- feat: ⏳ 5-minute alert — Windows notification from the app + the clock beeps once and wiggles, caption turns orange; a small wiggle every minute until the session ends (again after ⏩ +5 / +10)
- feat: ↗ open the app from the bubble — teal ↗ in the card header, "Open the Focus page" in the right-click menu, or double-click the clock: restores the Dream Routine window and opens Focus
- style: coloured card buttons — ▶ blue · ⏸ indigo · ⏭ purple · ⏩ +5 amber · ⏩ +10 orange · ↗ teal; white ring on hover
- perf: less lag between app and bubble — app clock ticks every 0.5 s (commands applied twice as fast), bubble polls every 0.7 s and re-reads 0.4 s / 0.8 s after a click

## v3.3.1 — 2026-12-06
- fix: false "bubble did not start" — the app checked only 4.5 s after launch (stop old copy + load 230 frames takes longer). It now waits up to 15 s for the clock's first hello
- fix: the status only reports real errors (missing / cannot / Traceback / failed lines), never a normal start line; alive window 4 → 6 s
- fix: no more automatic Edge pop-out (with the localhost bar) when the check is slow — just a hint to click 🫧 again
- log banner says v3.3

## v3.3.0 — 2026-12-06
- change (his ask): the clock icon always stays; while a session runs, a small time caption (dot in the state colour + mm:ss) sits just below the icon instead of replacing it. Right-click → "Hide/Show the time under the clock"

## v3.2.0 — 2026-12-06
- fix: 🫧 showed "Closed" while the app was open — Windows/corporate proxy settings made Python send the local request through the proxy. The widget now always talks to 127.0.0.1 directly (ProxyHandler({})), and logs the first connection error to widget.log
- fix: no duplicate timers — the in-app floating timer hides while the desktop bubble is on
- feat: ⏱ time-only pill — while a session is active the clock shows just the time in a small rounded pill (state colour border, tiny progress line, ☕/⏸/⏱ icon); the icon returns when nothing is running. Right-click → "Show the icon only" / "Show the time while running" (saved in config/widget.mode)

## v3.1.0 — 2026-12-05
- feat: 🫧 smooth float — the bob is pre-rendered in half-pixel steps (tools/bubble/frames.bin, 230 frames, 1.5 MB) and the window never moves; hover eases into a lift
- feat: soft opacity — 92% at rest, fades to 100% on hover / while the card is open
- feat: styled right-click menu (dark rounded card, icons, hover highlight, auto-closes) replaces the plain Windows menu
- style: details card rebuilt with pixel-sized fonts (no misalignment under display scaling): header band with dot · subject · state pill · ✕, big time, % done, status line, progress bar, shadowed pill buttons; popups 97% opacity
- feat: in the app, 🫧 is now an On/Off toggle with a green ring when on ("🫧 Bubble: On" on the Focus page); status checked with every sync; `/api/widget/stop`

## v3.0.0 — 2026-12-05
- feat: 🫧 3D floating clock — per-pixel-alpha layered window (Windows UpdateLayeredWindow via ctypes): smooth edges, soft drop shadow, glossy tile; hover = bigger + glow + lift; status dot baked in (art in tools/bubble/, 10 variants); falls back to the simple mode if layering isn't available
- feat: details card restyled like the app's glass cards (header with status dot + subject, big time, status, rounded progress bar, shadowed pill buttons with hover lift) and the right buttons per state: ▶ Start focus · ▶ Resume / ⏸ Pause · ⏭ Skip break · ☕ Start break · +5 · +10
- fix: clicking 🫧 while the clock is already running brings it to the front and opens its card (single-instance signal), instead of doing nothing
- feat: new bubble commands `skip` (skip the break) and `ext10`

## v2.9.0 — 2026-12-05
- style: 🫧 desktop bubble is now a floating alarm-clock icon (tools/clock.png): it bobs gently up and down, brightens + lifts on hover, and shows a small status dot (purple focus · green break · orange last 5 min · grey paused). Tap → a small rounded details card (subject, time, session, progress bar, ▶ ⏸ +5); tap again or ✕ to close. Drag + right-click menu unchanged

## v2.8.1 — 2026-12-05
- fix: 🫧 replaces 🪟 everywhere (floater + Focus page) — it opens the borderless desktop bubble; the Edge pop-out (with its localhost bar) is now only a fallback if the bubble can't start
- feat: the app checks 4 s after launch that the bubble is really running and shows why if not (bubble writes `config/widget.log`, e.g. "tkinter missing")
- style: smaller bubble (72 px) and smaller fonts

## v2.8.0 — 2026-12-05
- feat: 🫧 desktop bubble (`tools/timer_widget.pyw`, tkinter, no extra installs) — a borderless, round, always-on-top timer with NO browser title bar that floats over every app: time + progress ring, colour by state, tap to open a ▶ ⏸ +5 pill, drag anywhere (position saved), right-click menu. Start it from 🫧 on the floating timer; it then re-opens automatically with the app
- feat: the app pushes its timer state every second (`/api/timerstate`); the bubble reads it with a per-run token (`config/widget.token`, never committed) and queues commands (`/api/widget/cmd`, whitelist only)
- fix: the 1-second clock now runs from a Web Worker, so the timer, alerts and the bubble stay live while the app window is minimized

## v2.7.0 — 2026-12-05
- feat: ➖ shrink the floating timer to a round chat-style bubble (icon + time; gently pulses while running); tap the bubble to open it again; still draggable; remembered across restarts
- feat: ➖ / ⤢ in the pop-out window shrinks it to just the time and back

## v2.6.1 — 2026-12-05
- style: pop-out timer is now a compact pill (360×84) that looks like the in-app floater: icon · time + label · ▶ ⏸ +5 buttons; asks the browser to use this size instead of the last remembered one

## v2.6.0 — 2026-12-04
- feat: 🪟 pop-out timer — an always-on-top mini window (Document Picture-in-Picture) that floats over other apps, even when Dream Routine is minimized; live time, ▶ ⏸ +5 and start-waiting buttons; orange in the last 5 min, green on a break. Open it from 🪟 on the floater or "🪟 Pop out" on the Focus page
- verified (shell back): Python + JS syntax, server endpoints (agenda, quiz stats, tips, schedule) and all four mind maps (start with 6 boxes, open to 74–113)

## v2.5.0 — 2026-12-01
- feat: 🗺️ mind map opens one level per click — starts with root + main branches; a closed box shows "▸ N" with a dashed border; tap to open only its direct children, tap again to close; 📂 Open all / 📁 Close all; no text selection while clicking
- feat: 🪟 floating timer can be dragged anywhere; position remembered and kept inside the window
- content: AZ-700 map rebuilt from the KodeKloud course — 5 exam domains → 30 modules (with lesson numbers) → key concepts and exam facts

## v2.4.0 — 2026-12-01
- feat: 🟡 "Partly" flashcard grade (key 3) — card stays in its box and comes back tomorrow; new "🟡 Partly (N)" filter; "partly last time" badge
- feat: ⌨️ Focus timer settings accept typed numbers (Enter or click away to apply), ± buttons still work
- tips: new "🧠 Recall (things I keep forgetting)" section shows one item on every sign-in

## v2.3.0 — 2026-12-01
- feat: 🧠 Quiz cards show status — 🆕 Not attempted · 🔴 last < 70% · 🟡 70–84% · ✅ 85%+ — plus attempts, best score and last date; filters and a "🎯 Focus first" order (wrong-answer bank, then new, then lowest scores); button says ▶️ Start or 🔁 Retry
- feat: ⏱️ extend a focus session with ➕ 5 / ➕ 10 min (Focus page) or +5 (floater); a toast warns at 5 min left; extended minutes are saved to Statistics
- feat: 🪟 floating mini timer bottom-right on every page except Focus: live time, session/break label, ▶ ⏸ +5 and start-waiting buttons, click to open Focus; glows orange in the last 5 minutes

## v2.2.0 — 2026-11-30
- feat: 📋 Today's agenda on the Today page — shows the nightly nudge's `### 📅 Plan — <date>` table from `06-Weekly-Log.md`, or falls back to today's rows of the week's schedule table (dated rows + daily / weekday / weekend rows); P1 rows open by default, tap a row for "How exactly"
- feat: 🗺️ visual mind map — the first "## …map…" section of each mind-map note is drawn as a left-to-right tree (coloured branches, curved links, yellow leaves) with ➖ 🔄 ➕ zoom; per-exam selector chips
- style: long section lists on every reader page collapse into one "📑 Jump to a section" dropdown instead of rows of chips
- feat: 🧠 Mind map menu — shows any `notes/*mindmap*.md` as collapsible comparison cards with jump chips, search and PDF (chips to switch when there are several)
- style: agenda "How exactly" becomes numbered step cards (nothing trimmed) with colour chips for 🕒 times, ⏱️ durations, ⚡ speeds and 📒 log lines; P1/P2/P3 colour edges + 🔥💪📚 badges; bold text highlighted
