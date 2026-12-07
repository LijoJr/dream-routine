@echo off
REM Old entry point, kept so nothing breaks. It now just runs the windowless launcher "Dream Routine.pyw"
REM (no black window, waits until the app is ready, opens the app window). Prefer the Desktop / Start menu shortcut.
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw -3 "Dream Routine.pyw") || (start "" pythonw "Dream Routine.pyw")
