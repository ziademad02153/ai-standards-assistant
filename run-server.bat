@echo off
REM ============================================================
REM  RAGURA on a server, for the Task Scheduler (it needs no window).
REM  Starts the site, starts it again when it ends by itself or no longer answers, and writes what it says to data\logs.
REM  Another port:  run-server.bat 9000        End it with:  stop-server.bat
REM  To start the site by hand in a window use run.bat.
REM ============================================================
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  if not exist "data\logs" mkdir "data\logs"
  echo %date% %time%  Python was not found for the Windows account "%USERNAME%". Install it for all users and add it to PATH.>> "data\logs\python-not-found.txt"
  exit /b 1
)
python backend\server.py %*
