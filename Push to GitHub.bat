@echo off
REM Pushes the Dream App code to BOTH GitHub repositories:
REM   origin = PRIVATE repo  -> full history + tags (branch main)
REM   public = PUBLIC repo   -> clean history, no tags (local branch "public" pushed as main)
REM First time: create the EMPTY public repo on github.com (no README), run this, paste its HTTPS URL when asked.
REM Git Credential Manager opens a browser to sign in to GitHub the first time.
cd /d "%~dp0"

git remote get-url origin >nul 2>&1
if errorlevel 1 (
  set /p PRIV=Paste your PRIVATE repo URL: 
  call git remote add origin %%PRIV%%
)
git remote get-url public >nul 2>&1
if errorlevel 1 (
  set /p PUB=Paste your PUBLIC repo URL ^(e.g. https://github.com/you/dream-routine.git^): 
  call git remote add public %%PUB%%
)

echo === Syncing the clean public branch ===
py tools\sync_public_branch.py 2>nul || python tools\sync_public_branch.py

echo.
echo === PRIVATE (origin): full history + tags ===
git push -u origin main
git push origin --tags
echo.
echo === PUBLIC: clean history, no tags ===
git push public public:main
echo.
echo Done. Both repositories are up to date.
pause
