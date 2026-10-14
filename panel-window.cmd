@echo off
setlocal
rem Open the dashboard as its own application window, making sure the backend runs first.
rem The backend itself never owns a console (start-readout.ps1 launches a GUI interpreter);
rem this wrapper's own window closes as soon as the browser is launched.
rem Messages stay ASCII because cmd.exe decodes this file in the OEM codepage.
cd /d "%~dp0"

powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0open-panel.ps1"
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" echo Failed to open the panel (exit %RC%). Chrome or Edge must be installed.

endlocal & exit /b %RC%
