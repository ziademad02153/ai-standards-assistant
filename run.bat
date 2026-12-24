@echo off
REM ============================================================
REM  PhotonX launcher (Windows)
REM  Starts the FastAPI backend, which also serves the built interface.
REM  For development (backend + live interface together) use:  npm run dev
REM ============================================================
title PhotonX
cd /d "%~dp0"

REM ---- Port (override by passing one, e.g.  run.bat 8900) ----
if not "%~1"=="" (set PORT=%~1) else (set PORT=8900)

REM The settings of this machine (address of the Ollama server, models) stand in the file .env, see .env.example.

REM ---- Build the interface once if it has not been built yet ----
if not exist "frontend\dist\index.html" (
  echo   Building the interface for the first time...
  if not exist "node_modules" call npm install
  call npm run build
)

echo.
echo   ========================================
echo     PhotonX  -  starting server
echo   ========================================
echo.
echo   Open in the browser:  http://localhost:%PORT%
echo.

python -m uvicorn backend.main:app --host 0.0.0.0 --port %PORT%
pause
