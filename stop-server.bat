@echo off
REM Ends the site that run-server.bat keeps running. It starts again with its task, or with run-server.bat.
cd /d "%~dp0"
python backend\server.py stop
