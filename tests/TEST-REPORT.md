# 🧪 Dream Routine — test report

Run: 2026-12-26 18:08 · Linux · Python 3.10.12 · quick

**313/313 passed**

## 📈 Performance

| Measure | Result |
|---|---|
| ES256 verify (pure Python) | 26.3 ms each |
| timer push round-trip (app → server) | 1.2 ms avg |
| bubble button render (cached after first) | 132 ms |
| load /api/sync | 481 req/s · p50 25.3 ms · p95 194.8 · p99 223.6 · errors 0 |
| single client /api/sync | p50 1.5 ms · p95 2.3 ms |
| load heavy pages | 182 req/s · p50 42.9 ms · p95 117.5 · errors 0 |
| page load | 219 KB in 2.1 ms |
| stress burst (150 parallel) | 1000 req · 350 req/s · p99 1446 ms · max 1722 ms · errors 0 |
| soak 8s (app+bubble traffic ×8) | 2907 requests · errors 0 · memory 39→39 MB |

## 1 · Unit

- ✅ safe() blocks paths outside the Dream Routine folder
- ✅ writable(): notes/*.md and FINDINGS.md allowed
- ✅ writable() rejects traversal 'notes/../SECRET.md'
- ✅ writable() rejects traversal 'notes/../tasks/private.md'
- ✅ writable() rejects traversal 'notes/../Dream App/dreamapp.py.md'
- ✅ writable() rejects traversal 'notes/../../outside.md'
- ✅ writable() rejects traversal 'Notes/../SECRET.md'
- ✅ writable() rejects traversal 'notes\\..\\SECRET.md'
- ✅ writable() rejects non-markdown
- ✅ cbor(): maps, negative ints, text and bytes
- ✅ cbor(): true/false/null + arrays
- ✅ cbor(): rejects indefinite length
- ✅ b64u()/unb64u() round-trip all lengths
- ✅ ES256: valid signature accepted
- ✅ ES256: wrong data rejected
- ✅ ES256: public key not on the curve rejected
- ✅ RS256: valid signature accepted
- ✅ RS256: tampered signature rejected
- ✅ grade_card(): knew ×2 → box 3, partial keeps box
- ✅ grade_card(): miss → back to box 1
- ✅ parse_quiz(): title, options, correct answer, explanation; skips option-less
- ✅ quiz_cert(): names
- ✅ clean_settings() rejects or fixes {'refresh_seconds': 0}
- ✅ clean_settings() rejects or fixes {'theme': 'neon'}
- ✅ clean_settings() rejects or fixes {'accent': 'red;}'}
- ✅ 🫧 20 simultaneous launch clicks → exactly 1 launch
- ✅ 🫧 click while bubble is alive → no relaunch, card shown
- ✅ widget_error(): old errors before the last start are ignored
- ✅ widget_error(): a new error after start is reported
- ✅ toast XML: valid, text escaped, sticky = reminder with Open/Dismiss
- ✅ toast XML: normal toast has no buttons and opens the app on click
- ✅ no Windows → no native toasts (app falls back to browser notifications)
- ✅ today_agenda() / parse_tips() survive empty data

## 2 · API

- ✅ GET / serves the page
- ✅ fresh install asks for setup
- ✅ setup rejects a short password
- ✅ setup rejects a bad username
- ✅ setup creates the account and signs in
- ✅ session cookie is HttpOnly + SameSite
- ✅ second setup is refused
- ✅ GET /api/sync → 200 JSON when signed in
- ✅ GET /api/sync → 401 when signed out
- ✅ GET /api/dashboard → 200 JSON when signed in
- ✅ GET /api/dashboard → 401 when signed out
- ✅ GET /api/schedule → 200 JSON when signed in
- ✅ GET /api/schedule → 401 when signed out
- ✅ GET /api/agenda → 200 JSON when signed in
- ✅ GET /api/agenda → 401 when signed out
- ✅ GET /api/tips → 200 JSON when signed in
- ✅ GET /api/tips → 401 when signed out
- ✅ GET /api/cards → 200 JSON when signed in
- ✅ GET /api/cards → 401 when signed out
- ✅ GET /api/quizzes → 200 JSON when signed in
- ✅ GET /api/quizzes → 401 when signed out
- ✅ GET /api/labs → 200 JSON when signed in
- ✅ GET /api/labs → 401 when signed out
- ✅ GET /api/notes → 200 JSON when signed in
- ✅ GET /api/notes → 401 when signed out
- ✅ GET /api/settings → 200 JSON when signed in
- ✅ GET /api/settings → 401 when signed out
- ✅ GET /api/sessions → 200 JSON when signed in
- ✅ GET /api/sessions → 401 when signed out
- ✅ GET /api/widget/status → 200 JSON when signed in
- ✅ GET /api/widget/status → 401 when signed out
- ✅ POST /api/settings saves
- ✅ POST /api/log adds an inbox line
- ✅ POST /api/focus rejects 999 minutes
- ✅ POST /api/card grades a card
- ✅ POST /api/save edits a note
- ✅ bubble reads the timer state with its token
- ✅ bubble commands reach the app, unknown ones are dropped
- ✅ GET /icon.png → PNG app icon
- ✅ GET /manifest.webmanifest → app name + icon
- ✅ GET /api/version → version, no update pending
- ✅ GET /api/ping (lock screen keep-alive)
- ✅ timer has a revision setting (default 0 = off)
- ✅ revision 31 min rejected
- ✅ revision 5 min saved
- ✅ agenda row from the nudge plan has a stable key
- ✅ tick step 1
- ✅ ticks + remark come back with the agenda
- ✅ saved to data/agenda-checks.json for Claude's nudge (plan text + steps + remark)
- ✅ untick works
- ✅ bad key / bad date / bad step rejected
- ✅ agenda ticks need sign-in
- ✅ bubble learns how long since an app window talked to the server
- ✅ session tells the page whether native notifications are available
- ✅ POST /api/notify answers (ok=false off Windows / in test copies)
- ✅ /api/notify needs sign-in
- ✅ /api/version says whether an app window is open (notification click reuses it)
- ✅ 🚩 report saved to inbox/reports.md as an open line
- ✅ 🚩 pipes/newlines in a comment can't break the line format
- ✅ 🚩 empty comment rejected
- ✅ 🚩 /api/reports lists open and fixed, newest first
- ✅ 🚩 reports need sign-in
- ✅ ❓ doubts read from the notes' doubts table (course AZ-700, answered, to revisit)
- ✅ ❓ mark a doubt solved
- ✅ ❓ add a new doubt → new row waiting for Claude's answer, table stays intact
- ✅ ❓ the new doubt is listed as waiting (not answered)
- ✅ ❓ can't add doubts outside notes/
- ✅ 🖼️ diagrams: topic, caption, unlisted picture kept, missing file skipped
- ✅ 🖼️ picture served
- ✅ 🖼️ needs sign-in
- ✅ 🖼️ can't leave the diagrams folder or fetch other types
- ✅ 🎧 /api/sounds lists audio files only
- ✅ 🎧 a sound file is served as audio
- ✅ 🎧 sounds can't escape the folder / need sign-in
- ✅ ⏱ timed quiz result records time used / limit
- ✅ ⏳ milestone start time saves; empty time is allowed
- ✅ ⏳ bad milestone time rejected
- ✅ settings have an App & bubble section (bubble on at start, alerts 10/5/1)
- ✅ start with Windows (background service) is on by default
- ✅ app settings save; alert minutes cleaned (1–30, sorted, junk dropped)
- ✅ icons served in 16…512 px (crisp taskbar icon)
- ✅ manifest lists all icon sizes
- ✅ bye → not closed yet (a reload pings again within seconds)
- ✅ bye + 4 s of silence → bubble told the app is closed
- ✅ app talks again → not closed
- ✅ logout ends the session

## 2b · Assistant

- ✅ 🤖 /api/bot/send needs sign-in
- ✅ 🤖 /api/bot/poll needs sign-in
- ✅ 🤖 /api/bot/stop needs sign-in
- ✅ 🤖 /api/bot/undo needs sign-in
- ✅ 🤖 /api/bot/status needs sign-in
- ✅ 🤖 another website can't use it (bad Origin)
- ✅ 🤖 a question is answered; odd characters survive; message never on the command line
- ✅ 🤖 the chat continues (session resumed)
- ✅ 🤖 bad session / mode / empty message refused
- ✅ 🤖 not signed in → says exactly what to do
- ✅ 🤖 one answer at a time
- ✅ 🤖 Stop ends it within seconds
- ✅ 🤖 Fix edits a note and lists only what it changed
- ✅ 🤖 Undo puts the note back and keeps what you typed meanwhile
- ✅ 🤖 nothing left to undo → clear message
- ✅ 🤖 Undo refuses to overwrite newer work
- ✅ 🤖 a fix that breaks the app's code is put back automatically
- ✅ 🤖 Ask mode has no edit or shell tool; permissions are never skipped
- ✅ 🤖 sign-in data, bubble token and private tasks are denied
- ✅ 🤖 it can't edit its own guard, the weekly log or results
- ✅ 🤖 can be switched off in Settings; unknown model names dropped

## 3 · Security

- ✅ /api/file never leaks 'Dream App/config/auth.json'
- ✅ /api/file never leaks 'Dream App/./config/auth.json'
- ✅ /api/file never leaks 'Dream App//config/auth.json'
- ✅ /api/file never leaks './Dream App/config/auth.json'
- ✅ /api/file never leaks 'dream app/config/auth.json'
- ✅ /api/file never leaks 'Dream App/config/../config/auth.json'
- ✅ /api/file never leaks 'notes/../Dream App/config/auth.json'
- ✅ /api/file never leaks 'tasks/private.md'
- ✅ /api/file never leaks '../../etc/passwd'
- ✅ /api/save refuses 'notes/../SECRET.md'
- ✅ /api/save refuses 'notes/../Dream App/x.md'
- ✅ /api/save refuses 'notes/../../evil.md'
- ✅ /api/save refuses 'SECRET.md'
- ✅ POST from another website (bad Origin) refused
- ✅ non-JSON POST refused (no simple-form CSRF)
- ✅ DNS-rebinding Host header refused
- ✅ bubble endpoints need the token
- ✅ malformed JSON → error, server stays up
- ✅ forged session cookie refused
- ✅ page sends anti-framing + nosniff headers
- ✅ X-Frame-Options DENY + nosniff + no-store
- ✅ fingerprint login with no credential set up → 404
- ✅ fingerprint setup needs the password

## 4 · Concurrency

- ✅ 60 parallel log writes → none lost
- ✅ 60 parallel flashcard grades → all saved, JSON valid
- ✅ 60 parallel focus minutes → total 60
- ✅ 60 parallel focus sessions → all saved
- ✅ parallel logins succeed

## 5 · Bubble logic

- ✅ running focus → Pause, +5, +10, ⏭ Done
- ✅ paused focus → Resume, +5, +10, ⏭ Done
- ✅ revision waiting → Start revision + Skip
- ✅ revision running → Pause + Skip revision
- ✅ waiting → Start session
- ✅ break → Pause + Skip break
- ✅ nothing running → Start focus
- ✅ last 5 minutes → orange 'last5' state
- ✅ plenty of time → 'focus' state
- ✅ bubble start: an old alert is not replayed
- ✅ new alert → 2 s wiggle
- ✅ same alert → no second wiggle
- ✅ break buttons use the green styles
- ✅ button art: 60×32 image
- ✅ button art: corners blend into the card (anti-aliased, no square edges)
- ✅ button art: gradient goes light → dark
- ✅ button art: left edge has smooth in-between shades
- ✅ 4 focus buttons fit inside the 380 px card (est. 7.5 px/char + padding)

## 6 · Load / performance

- ✅ /api/sync for one window (real use): p95 < 50 ms
- ✅ /api/sync under 20 parallel clients (stress-ish): no errors, p95 < 1 s
- ✅ dashboard/agenda/cards/quizzes: p95 < 500 ms, no errors
- ✅ page HTML < 600 KB and served < 300 ms

## 7 · Stress

- ✅ burst of 150 parallel clients: < 1% errors
- ✅ 100 stalled connections → app still answers in < 1 s
- ✅ 5 MB request handled (stored line capped at 600 chars), server alive
- ✅ 15 rapid 🫧 clicks over HTTP → at most 1 real launch

## 8 · Soak

- ✅ soak 8s: no errors
- ✅ soak: memory growth < 30 MB

## 9 · Frontend

- ✅ page JavaScript parses (node --check)
- ✅ no duplicate element ids in the static HTML
- ✅ function restartApp() exists
- ✅ function fingerprintLogin() exists
- ✅ function fingerprintSetup() exists
- ✅ function launchBubble() exists
- ✅ function toggleBubble() exists
- ✅ function timerAction() exists
- ✅ function pushTimerState() exists
- ✅ no localStorage of secrets (passwords/tokens)
- ✅ function alarm5() exists
- ✅ function distracted() exists
- ✅ function clearPhaseAlerts() exists
- ✅ function nextQuote() exists
- ✅ 🖥️ page boots and signs in with the session cookie
- ✅ 🖥️ break ends → 'Break over' popup, next session waits for a click
- ✅ 🖥️ starting the session closes the old 'Break over' popup
- ✅ 🖥️ stale copy of a finished break → no false 'Break over' alert
- ✅ 🖥️ timer change in another window is mirrored here
- ✅ 🖥️ no alert with 20 min left
- ✅ 🖥️ ⏰ 10 minutes left → popup
- ✅ 🖥️ …10-min alert fires once
- ✅ 🖥️ ⏰ 5 minutes left → popup with +5
- ✅ 🖥️ ⏰ 1 minute left → popup
- ✅ 🖥️ alerts recorded once each
- ✅ 🖥️ bubble gets an alert timestamp to wiggle
- ✅ 🖥️ +5 min re-arms the alerts
- ✅ 🖥️ break: no 10/5-min alerts
- ✅ 🖥️ ☕ break: 1 minute left → popup
- ✅ 🖥️ opening the app late doesn't fire stale alerts (8 min left → no 10-min alert)
- ✅ 🖥️ 💥 each hit shows a different quote
- ✅ 🖥️ 💥 hits are counted
- ✅ 🖥️ 💥 first quote is his own line
- ✅ 🖥️ bubble +10 adds 10 minutes
- ✅ 🖥️ bubble 💥 counts a distraction
- ✅ 🖥️ ⏭ finish early saves the minutes actually focused (15)
- ✅ 🖥️ ⏭ finish early → break is ready and waits for a click
- ✅ 🖥️ 📝 revision enabled → revision phase waits after the session
- ✅ 🖥️ 📝 revision shows on the Focus page labels
- ✅ 🖥️ 📝 revision runs for its own length (5 min)
- ✅ 🖥️ 📝 skipping the revision (bubble ⏭) goes to the break
- ✅ 🖥️ bubble ⏭ during focus = finish early (not ignored)
- ✅ 🖥️ ✅ ticking a step updates the count
- ✅ 🖥️ ✅ tick + remark saved on the server
- ✅ 🖥️ ✅ Mark all done ticks every step
- ✅ 🖥️ 🧠 quiz shows ← Previous (disabled on Q1), 🤷 Don't know and Skip
- ✅ 🖥️ 🤷 Don't know reveals the right answer and moves the button to Next
- ✅ 🖥️ Next goes to question 2
- ✅ 🖥️ ← Previous goes back and shows the earlier answer
- ✅ 🖥️ 🔔 schedule alert fires once, not again after a reload / in a second window
- ✅ 🖥️ 🖱️ Start break + an accidental second click does NOT skip the break
- ✅ 🖥️ 🖱️ a deliberate Skip a few seconds later still works
- ✅ 🖥️ 👑 a second window doesn't end phases or alert while another window owns the timer
- ✅ 🖥️ 👑 when the owner window is gone, this window takes over
- ✅ 🖥️ 🚩 report dialog names the exact quiz question
- ✅ 🖥️ 🚩 report sent from the dialog
- ✅ 🖥️ 🎓 quiz shows course chips (All + each course)
- ✅ 🖥️ 🎓 picking a course shows only that course's quizzes
- ✅ 🖥️ 📌 coming back to Quiz keeps the chosen course
- ✅ 🖥️ 📌 choices are saved for the next app start
- ✅ 🖥️ 🏷️ hovering AZ-700 explains it (Azure Network Engineer Associate)
- ✅ 🖥️ 🏷️ hovering CKA explains it (Certified Kubernetes Administrator)
- ✅ 🖥️ ❓ Mistakes & doubts → Doubts tab lists doubts with a hidden answer
- ✅ 🖥️ ➕ last 5 minutes → +1 and +2 buttons appear
- ✅ 🖥️ ➕ +2 adds 2 minutes
- ✅ 🖥️ ➕ with plenty of time left, no +1/+2 (just +5/+10)
- ✅ 🖥️ 🎧 focus sounds: your files + YouTube streams (lofi radio built in) + brown/white noise
- ✅ 🖥️ 🎧 sound files from Dream App/sounds appear as buttons
- ✅ 🖥️ 🎧 choosing a sound is remembered
- ✅ 🖥️ 🎧 preview lasts 15 s (not half a second)
- ✅ 🖥️ 🎧 YouTube link parsing
- ✅ 🖥️ ⏱ timed quiz shows a clock and a difficulty level
- ✅ 🖥️ ⏱ difficulty sets the time: (hard) tag = 120 s, (easy) = 45 s
- ✅ 🖥️ 🔒 money amounts are wrapped as private (₹6 LPA, ₹41,881), IP ranges are not
- ✅ 🖥️ 🔒 hidden by default on start, no privacy button in the top bar
- ✅ 🖥️ ⚙️ Settings has 🔒 Privacy (switch on = hidden) and 🔄 App (Restart + version)
- ✅ 🖥️ 👁 switching it off shows the figures
- ✅ 🖥️ 🧹 sidebar no longer has the theme switch or the restart button (both in Settings)
- ✅ 🖥️ 💬 hover shows a readable tooltip (our own box, native black box suppressed)
- ✅ 🖥️ 🔘 quiz timer is an ON/OFF switch (role=switch) with a state label
- ✅ 🖥️ 📚 bubble gets today's study = saved sessions + the running one (50 + 10 min)
- ✅ 🖥️ 📚 and today's goal in minutes
- ✅ 🖥️ ⏱️ no floating mini timer over pages by default
- ✅ 🖥️ ⏱️ it comes back when switched on in Settings
- ✅ 🖥️ ⏳ within 3 days → live 47h 59m style countdown
- ✅ 🖥️ ⏳ further away or already past → no countdown
- ✅ 🖥️ ⏳ it ticks every second
- ✅ 🖥️ ⏳ format: 3 days = 72h 00m 00s, never negative
- ✅ 🖥️ 🤖 bubble is on every page; panel opens on click
- ✅ 🖥️ 🤖 message box is one line tall, so the chat gets the room
- ✅ 🖥️ 🤖 question → answer in the panel, with the page as context
- ✅ 🖥️ 🤖 an answer can't run code in the app (script, onerror, javascript: links removed)
- ✅ 🖥️ 🤖 a fix shows the changed file and an Undo button
- ✅ 🖥️ 🤖 Undo works from the panel
- ✅ 🖥️ 🤖 a tap inside the chat keeps it open
- ✅ 🖥️ 🤖 a tap elsewhere closes the window; chat, session and draft are still there
- ✅ 🖥️ 🤖 bubble drags, stays where dropped, and a drag doesn't open the chat
- ✅ 🖥️ 🤖 bubble can't be lost off-screen
- ✅ 🖥️ 🤖 hidden during a timed quiz
- ✅ 🖥️ no JavaScript errors on the page

## 10 · App launcher

- ✅ launcher sees the running server and its version
- ✅ launcher sees 'nothing running' on a free port
- ✅ launcher has an icon to use

## 10b · Sleep / wake

- ✅ window check is safe off Windows (None = can't tell)
- ✅ idle stop is skipped while a Dream Routine window is open
- ✅ idle clock resets after the PC was asleep
- ✅ launcher --boot starts only the server (Windows sign-in)

## 11 · Brute force

- ✅ brute force: 5 wrong passwords → locked (429)
- ✅ wrong passwords are slowed down (~0.8 s each)
- ✅ the right password is also locked out during the lockout
- ✅ already signed-in sessions keep working during a lockout

## 12 · Restart

- ✅ 🔄 restart: server comes back
- ✅ 🔄 restart: still signed in
- ✅ 🔄 restart: bubble token kept (bubble keeps working)
- ✅ 🔄 restart: handoff file deleted

## 13 · Idle shutdown

- ✅ idle shutdown: server exits on its own when no window is open
- ✅ normal mode (tests / old .bat): server keeps running
