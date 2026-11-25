@echo off
REM Dream Routine app launcher.
REM 1) stops any old Dream Routine server still holding port 8788 (so you always get the latest version)
REM 2) starts the server minimized  3) opens it as a desktop-style window (Edge app mode)  4) auto-pushes code to GitHub
REM Close the minimized "Dream Server" window on the taskbar to stop the server.
cd /d "%~dp0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8788" ^| findstr "LISTENING"') do taskkill /PID %%p /F >nul 2>&1
start "Dream Server" /min cmd /c "py dreamapp.py || python dreamapp.py || (echo Python not found - install from python.org with 'Add to PATH' ticked & pause)"
REM 4) background: push any new app versions to GitHub (private + public), silently, using your saved login
start "" /min cmd /c "tools\auto_push.bat"
timeout /t 2 /nobreak >nul
start "" msedge --app=http://localhost:8788
