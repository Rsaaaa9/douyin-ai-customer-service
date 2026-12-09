@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "OUT=%~dp0diagnose.txt"
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"

echo ==== diagnose %date% %time% ==== > "%OUT%"
echo cwd: %CD% >> "%OUT%"
echo. >> "%OUT%"
echo [1] python: %PY% >> "%OUT%"
if exist "%PY%" (echo     bundled python found >> "%OUT%") else (echo     bundled python not found; using PATH python >> "%OUT%")
echo. >> "%OUT%"
echo [2] version >> "%OUT%"
"%PY%" --version >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo [3] import modules >> "%OUT%"
"%PY%" -c "import bot, web, store; print('import ok')" >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo [4] port 8765 >> "%OUT%"
netstat -ano | findstr :8765 >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo [5] files >> "%OUT%"
dir /b >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo [6] web assets >> "%OUT%"
dir /b web >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo [7] data files >> "%OUT%"
dir /b data >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo [8] smoke test >> "%OUT%"
"%PY%" bot.py --logs >> "%OUT%" 2>&1
echo. >> "%OUT%"
type "%OUT%"
echo.
echo Wrote diagnose.txt
pause
