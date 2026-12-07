@echo off
setlocal
cd /d "%~dp0"
py -3 -c "import PIL,numpy,tkinter" >nul 2>&1
if errorlevel 1 (
  echo Python packages are missing. Run: py -3 -m pip install -r requirements.txt
  pause
  exit /b 1
)
start "" pyw.exe -3 "%~dp0main.py" %*

