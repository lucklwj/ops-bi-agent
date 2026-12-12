@echo off
rem Double-clickable wrapper: Windows opens .ps1 with Notepad by default,
rem so cmd/double-click users go through PowerShell explicitly.
setlocal
cd /d "%~dp0"

where pwsh >nul 2>nul
if %errorlevel%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
)
set "EXITCODE=%errorlevel%"
if not "%EXITCODE%"=="0" (
  echo.
  echo [run.cmd] Startup failed with exit code %EXITCODE%. See errors above.
  pause
)
exit /b %EXITCODE%
