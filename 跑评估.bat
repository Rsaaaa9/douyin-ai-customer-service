@echo off
setlocal
cd /d "%~dp0"

set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"

echo Running 1200 evaluation cases...
echo.
"%PY%" bot.py --eval
echo.
echo Results appended to logs\turns.jsonl.
echo Open http://127.0.0.1:8765/#logs and filter "pending" to review failures.
pause
