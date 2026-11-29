@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem =========================================================
rem  TOOLS.bat - the Whilx tool page: every tool the team built,
rem  what it does and what it needs, with an Open button. Each tool
rem  starts in its own window. The dashboard itself is RUN.bat.
rem
rem  It finds Python as RUN.bat does, installs any package the tools
rem  miss, then runs tools\Hub\tools_hub.py (http://127.0.0.1:5070/).
rem  It pulls nothing: the updates come with RUN.bat.
rem =========================================================

chcp 65001 >nul 2>&1
title Whilx tools

rem --- Enable ANSI color in this console window (the banner, as RUN.bat shows it) ---
reg add "HKCU\Console" /v VirtualTerminalLevel /t REG_DWORD /d 1 /f >nul 2>&1
for /f %%a in ('echo prompt $E ^| cmd') do set "ESC=%%a"

cls
echo.
echo %ESC%[96m  #   #  #   #  #####  #     #   #%ESC%[0m
echo %ESC%[96m  #   #  #   #    #    #      # # %ESC%[0m
echo %ESC%[96m  # # #  #####    #    #       #  %ESC%[0m
echo %ESC%[96m  ## ##  #   #    #    #      # # %ESC%[0m
echo %ESC%[96m  #   #  #   #  #####  #####  #   #%ESC%[0m
echo.
echo %ESC%[36m  W   H   I   L   X%ESC%[0m
echo %ESC%[97m  Tools%ESC%[0m
echo %ESC%[36m  ==========================================%ESC%[0m
echo.

call :find_python
if errorlevel 1 (
  pause
  exit /b 1
)

pushd "%~dp0"

rem --- Install the packages the tools need and this Python lacks ---
set "MISSING="
for /f "delims=" %%M in ('""%PY%" tools\Hub\tools_hub.py --missing"') do set "MISSING=%%M"
if defined MISSING (
  echo   Missing: !MISSING! - installing...
  "%PY%" -m pip install !MISSING!
  if errorlevel 1 echo   Install failed. Run by hand: "%PY%" -m pip install !MISSING!
)

rem --- The tool page; it opens the browser itself ---
set "PYTHONDONTWRITEBYTECODE=1"
"%PY%" tools\Hub\tools_hub.py %*
if errorlevel 1 pause

popd
endlocal
exit /b 0


rem  The same finder as in RUN.bat, so the tools see the same Python and the
rem  same packages as the dashboard. Keep the copies identical (RUN.bat,
rem  RUN_CHECK.bat, TOOLS.bat).
rem =========================================================
rem  :find_python - sets PY to a Python 3 on this computer.
rem  Returns errorlevel 1 if there is none.
rem  Preference order: Python 3.11 first, then any Python 3.x.
rem =========================================================
:find_python
setlocal EnableExtensions EnableDelayedExpansion

set "PY="

rem 1. Local project venv (future-proofing)
if exist "%~dp0venv\Scripts\python.exe" set "PY=%~dp0venv\Scripts\python.exe"
if defined PY goto :found

rem 2. Prefer Python 3.11 via py launcher
where py >nul 2>&1
if not errorlevel 1 (
  py -3.11 -c "" >nul 2>&1
  if not errorlevel 1 for /f "delims=" %%I in ('py -3.11 -c "import sys;print(sys.executable)"') do set "PY=%%I"
)
if defined PY goto :found

rem 3. Prefer Python 3.11 in common install locations
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not defined PY if exist "%ProgramFiles%\Python311\python.exe"           set "PY=%ProgramFiles%\Python311\python.exe"
if not defined PY if exist "%ProgramFiles(x86)%\Python311\python.exe"      set "PY=%ProgramFiles(x86)%\Python311\python.exe"
if defined PY goto :found

rem 4. Fall back: any Python 3 via py launcher
where py >nul 2>&1
if not errorlevel 1 (
  for /f "delims=" %%I in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%I"
)
if defined PY goto :found

rem 5. Fall back: python / python3 on PATH (verify Python 3.x, not Python 2)
for %%C in (python python3) do (
  if not defined PY (
    for /f "delims=" %%I in ('%%C -c "import sys; print(sys.executable if sys.version_info[0]^>=3 else '')" 2^>nul') do set "PY=%%I"
  )
)
if defined PY goto :found

rem 6. Fall back: other Python versions in common install locations
for %%V in (313 312 310 39) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
  if not defined PY if exist "%ProgramFiles%\Python%%V\python.exe"           set "PY=%ProgramFiles%\Python%%V\python.exe"
  if not defined PY if exist "%ProgramFiles(x86)%\Python%%V\python.exe"      set "PY=%ProgramFiles(x86)%\Python%%V\python.exe"
)

if not defined PY (
  echo.>&2
  echo Python 3 not found on this computer.>&2
  echo Download it from: https://www.python.org/downloads/>&2
  echo During install, tick "Add Python to PATH".>&2
  echo.>&2
  endlocal
  exit /b 1
)

:found
echo Using Python: %PY%
endlocal & set "PY=%PY%"
exit /b 0
