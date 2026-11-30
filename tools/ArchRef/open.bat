@echo off
rem Opens System Architecture Reference.html so Save writes straight into the file (no Save-as window).
rem Keep the window that opens; closing it stops saving. Made by the arch-ref build: do not edit here.
title System Architecture Reference
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "%~dp0sar_server.py" "System Architecture Reference.html"
  goto :end
)
where python >nul 2>&1
if not errorlevel 1 (
  python "%~dp0sar_server.py" "System Architecture Reference.html"
  goto :end
)
echo Python 3 is not installed on this computer, so the page can't save into its file.
echo Install it from python.org, or open the page from claude.ai.
pause
:end
if errorlevel 1 pause
