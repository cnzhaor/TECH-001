@echo off
setlocal
cd /d "%~dp0" || goto failed
set "version_check=import sys; sys.exit(0 if sys.version_info.major == 3 and sys.version_info.minor >= 11 else 1)"
set "studio_env=.venv"
if not exist ".venv" goto find_python
".venv\Scripts\python.exe" -c "%version_check%" >nul 2>&1
if not errorlevel 1 goto start_studio

rem Keep an incompatible or non-Windows environment intact.
set "studio_env=.venv-win"
if not exist ".venv-win\Scripts\python.exe" goto find_python
".venv-win\Scripts\python.exe" -c "%version_check%" >nul 2>&1
if not errorlevel 1 goto start_studio

:find_python
for %%P in ("py -3.12" "py -3" "python" "python3") do (
  %%~P -c "%version_check%" >nul 2>&1
  if not errorlevel 1 (
    %%~P -m venv "%studio_env%" || goto failed
    goto start_studio
  )
)
echo Install Python 3.11 or newer ^(3.12 recommended^), then reopen this launcher.
goto stop

:start_studio
set "studio_python=%studio_env%\Scripts\python.exe"
"%studio_python%" --version
"%studio_python%" -m pip install --disable-pip-version-check -r requirements-collection.txt || goto failed

"%studio_python%" -m scripts.studio --open || goto failed
exit /b 0

:failed
echo Studio startup failed. Check the error above.
:stop
pause
exit /b 1
