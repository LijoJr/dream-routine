@echo off
REM ONE-TIME: creates your PUBLIC GitHub repo automatically and pushes the clean version.
REM Uses GitHub CLI ("gh"). If it's missing, installs it with winget. You sign in once in the browser.
cd /d "%~dp0"
setlocal
set NAME=dream-routine

where gh >nul 2>&1
if errorlevel 1 (
  echo Installing GitHub CLI...
  winget install --id GitHub.cli -e --accept-source-agreements --accept-package-agreements
  set "PATH=%PATH%;%ProgramFiles%\GitHub CLI"
)
where gh >nul 2>&1 || (echo GitHub CLI not found. Close this window, open it again, and re-run. & pause & exit /b 1)

gh auth status >nul 2>&1 || gh auth login --hostname github.com --git-protocol https --web

py tools\sync_public_branch.py 2>nul || python tools\sync_public_branch.py

git remote get-url public >nul 2>&1
if errorlevel 1 (
  echo Creating public repo "%NAME%" on your GitHub account...
  gh repo create %NAME% --public --description "Offline study + routine dashboard: focus timer, stats, flashcards, quizzes, notes" || (echo Repo may already exist - linking it instead.)
  for /f "delims=" %%u in ('gh repo view %NAME% --json url -q .url') do git remote add public %%u.git
)

echo Pushing clean public version...
git push public public:main
echo Pushing private version...
git push origin main
git push origin --tags
echo.
for /f "delims=" %%u in ('gh repo view %NAME% --json url -q .url') do echo Public repo: %%u
echo Done. From now on every app launch pushes both automatically.
pause
