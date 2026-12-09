@echo off
setlocal
cd /d "%~dp0"

set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"

netstat -ano | findstr ":8765" | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo Server is already running. Opening http://127.0.0.1:8765 ...
  start "" http://127.0.0.1:8765
  exit /b 0
)

echo Starting Qinghe AI customer service...
echo Open: http://127.0.0.1:8765
echo Keep this window open. Closing it stops the server.
echo.

start "" cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:8765"
"%PY%" web.py --port 8765 > "%~dp0launcher.log" 2>&1

echo.
echo Server stopped. Log:
type "%~dp0launcher.log"
echo.
pause
