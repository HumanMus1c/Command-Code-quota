@echo off
setlocal
rem Open the dashboard as its own application window, making sure the backend runs first.
rem The window is pywebview on the system WebView2 runtime, hosted by a GUI interpreter -
rem so neither the backend nor the panel owns a console, and this wrapper's own window
rem closes as soon as the panel process is on its way.
rem Messages stay ASCII because cmd.exe decodes this file in the OEM codepage.
cd /d "%~dp0"

powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0open-panel.ps1"
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" echo Failed to open the panel (exit %RC%). Needs pywebview in .venv and the WebView2 runtime; see open-panel.ps1 output.

endlocal & exit /b %RC%
