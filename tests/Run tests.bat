@echo off
REM Runs the full Dream Routine test suite on a temporary copy (your data is never touched).
cd /d "%~dp0.."
py tests\run_all.py %* || python tests\run_all.py %*
echo.
echo Report: tests\TEST-REPORT.md
pause
