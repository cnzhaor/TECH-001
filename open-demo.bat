@echo off
setlocal
pushd "%~dp0" || exit /b 1

if exist ".venv\Scripts\python.exe" goto run_venv
start "" "demo\index.html"
goto finished

:run_venv
".venv\Scripts\python.exe" -X utf8 -m scripts.demo --open %*
goto finished

:finished
set "DEMO_EXIT=%ERRORLEVEL%"
popd
if not "%DEMO_EXIT%"=="0" pause
exit /b %DEMO_EXIT%
