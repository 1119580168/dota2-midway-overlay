@echo off
setlocal
cd /d "%~dp0"
py -3 main.py --setup
echo.
echo Add -gamestateintegration to Dota 2 Steam Launch Options, then restart Dota.
pause

