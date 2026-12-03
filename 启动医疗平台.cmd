@echo off
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0runtime\python\python.exe" -B -X utf8 "%~dp0launch.py" %*
if errorlevel 1 pause
