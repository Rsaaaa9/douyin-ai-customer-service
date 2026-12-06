@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 诊断

set "OUT=%~dp0诊断结果.txt"
echo ==== 诊断 %date% %time% ==== > "%OUT%"
echo 当前目录: %CD% >> "%OUT%"
echo. >> "%OUT%"

set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
echo [1] 随附 Python 路径 >> "%OUT%"
echo     %PY% >> "%OUT%"
if exist "%PY%" (echo     存在 >> "%OUT%") else (echo     不存在 >> "%OUT%")
echo. >> "%OUT%"

if exist "%PY%" (
  echo [2] 版本 >> "%OUT%"
  "%PY%" --version >> "%OUT%" 2>&1
) else (
  echo [2] 系统 python >> "%OUT%"
  where python >> "%OUT%" 2>&1
  python --version >> "%OUT%" 2>&1
)
echo. >> "%OUT%"

echo [3] 能否导入模块 >> "%OUT%"
"%PY%" -c "import bot, web, store; print('import ok')" >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo [4] 8765 端口占用（若下面有行，说明已被占用） >> "%OUT%"
netstat -ano | findstr :8765 >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo [5] 文件清单 >> "%OUT%"
dir /b >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo [6] web 前端资源 >> "%OUT%"
dir /b web >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo [7] 数据文件 >> "%OUT%"
dir /b data >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo [8] 试跑 1 条评估 >> "%OUT%"
"%PY%" bot.py --ask "什么时候发货" >> "%OUT%" 2>&1

type "%OUT%"
echo.
echo 已生成：诊断结果.txt
echo 把它整个发我即可。
pause
