@echo off
setlocal
cd /d "%~dp0"
py -3 main.py --start-dota
if errorlevel 1 pause

