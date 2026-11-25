@echo off
REM Runs silently in the background every time the app starts (from "Start Dream App.bat").
REM 1) snapshots ALL your Dream Routine changes into the PRIVATE repo (full backup; sign-in file excluded)
REM 2) rebuilds the clean PUBLIC branch (app code only)  3) pushes both with your saved GitHub login
REM Result of every run -> Dream App\tools\push-log.txt (never committed).
cd /d "%~dp0.."
where git >nul 2>&1 || exit /b 0
set LOG=tools\push-log.txt
echo ==== %date% %time% ==== >> %LOG%
git add -A >> %LOG% 2>&1
git diff --cached --quiet || git commit -q -m "snapshot: %date% %time%" >> %LOG% 2>&1
py tools\sync_public_branch.py >> %LOG% 2>&1 || python tools\sync_public_branch.py >> %LOG% 2>&1
git remote get-url origin >nul 2>&1 && (
  git -c credential.interactive=never push -q origin main >> %LOG% 2>&1
  git -c credential.interactive=never push -q origin --tags >> %LOG% 2>&1
)
git remote get-url public >nul 2>&1 && (
  git -c credential.interactive=never push -q public public:main >> %LOG% 2>&1
)
echo done >> %LOG%
