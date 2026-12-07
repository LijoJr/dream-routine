@echo off
REM Old entry point, kept so nothing breaks. It runs the windowless launcher tools\launcher.pyw
REM (no black window, waits until the app is ready, opens the app window). Prefer the "Dream Routine" Start-menu shortcut.
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw -3 "tools\launcher.pyw") || (start "" pythonw "tools\launcher.pyw")
