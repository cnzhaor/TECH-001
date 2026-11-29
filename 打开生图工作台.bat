@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import PIL" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements-collection.txt || goto failed
)
".venv\Scripts\python.exe" -m scripts.studio --open || goto failed
exit /b 0
:failed
echo The studio requires Python 3.12 and Pillow. See README.md.
pause
