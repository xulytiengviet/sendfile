@echo off
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
if errorlevel 1 goto fail
if not exist ".venv\.installed" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto fail
  echo ok>".venv\.installed"
)
".venv\Scripts\python.exe" app.py %*
pause
exit /b
:fail
echo Cai dat that bai. Kiem tra Python va Internet.
pause
exit /b 1
