# 🧪 Dream Routine — test report

Run: 2026-12-06 15:11 · Linux · Python 3.10.12 · quick

**137/138 passed**

## 📈 Performance

| Measure | Result |
|---|---|
| ES256 verify (pure Python) | 26.9 ms each |
| timer push round-trip (app → server) | 1.2 ms avg |
| bubble button render (cached after first) | 228 ms |
| load /api/sync | 345 req/s · p50 41.9 ms · p95 176.0 · p99 233.5 · errors 0 |
| load heavy pages | 146 req/s · p50 50.0 ms · p95 163.2 · errors 0 |
| page load | 150 KB in 4.4 ms |
| stress burst (150 parallel) | 1000 req · 236 req/s · p99 2012 ms · max 3368 ms · errors 0 |
| soak 8s (app+bubble traffic ×8) | 3207 requests · errors 0 · memory 34→34 MB |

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
- ✅ logout ends the session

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

- ✅ running focus → Pause, +5, +10
- ✅ paused focus → Resume, +5, +10
- ✅ waiting → Start session
- ✅ break → Pause + Skip break
- ✅ nothing running → Start focus
- ✅ last 5 minutes → orange 'last5' state
- ✅ plenty of time → 'focus' state
- ✅ 5-min alert fires once (then only a light wiggle each minute)
- ✅ after +5/+10 the alert can fire again
- ✅ button art: 60×32 image
- ✅ button art: corners blend into the card (anti-aliased, no square edges)
- ✅ button art: gradient goes light → dark
- ✅ button art: left edge has smooth in-between shades
- ✅ card buttons fit inside 300 px (est. 7.5 px/char + padding)

## 6 · Load / performance

- ❌ /api/sync under 20 parallel clients: p95 < 150 ms, no errors — `{'n': 400, 'rps': 344.6125120526491, 'p50': 41.891634999956295, 'p95': 176.04904699965118, 'p99': 233.48761599936552, 'max': 237.88822300048196, 'err': 0}`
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

## 10 · Brute force

- ✅ brute force: 5 wrong passwords → locked (429)
- ✅ wrong passwords are slowed down (~0.8 s each)
- ✅ the right password is also locked out during the lockout
- ✅ already signed-in sessions keep working during a lockout

## 11 · Restart

- ✅ 🔄 restart: server comes back
- ✅ 🔄 restart: still signed in
- ✅ 🔄 restart: bubble token kept (bubble keeps working)
- ✅ 🔄 restart: handoff file deleted
