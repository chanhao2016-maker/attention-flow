@echo off
REM Double-click to fetch the latest data, build, and open the site.
cd /d "%~dp0"
python run.py %*
if errorlevel 1 pause
