@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 青禾智服 · AI 客服工作台（关掉本窗口=停止服务）

set "LOG=%~dp0启动日志.txt"
echo ==== 启动 %date% %time% ==== > "%LOG%"

set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if exist "%PY%" (
  echo [1/2] 找到随附 Python
) else (
  set "PY=python"
  echo [1/2] 未找到随附 Python，改用系统 python
)

echo.
echo   青禾智服 · AI 客服工作台
echo   打开：http://127.0.0.1:8765
echo.
echo   五个页面：
echo     对话      http://127.0.0.1:8765/
echo     会话日志  http://127.0.0.1:8765/#logs
echo     效果评估  http://127.0.0.1:8765/#eval
echo     数据周报  http://127.0.0.1:8765/#report
echo     知识库    http://127.0.0.1:8765/#kb
echo.
echo   注意：不要关闭本窗口，关闭即停止服务。
echo   如果浏览器打不开，请双击“诊断.bat”。
echo.

start "" /b cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:8765"

"%PY%" web.py --port 8765 > "%LOG%" 2>&1

echo.
echo ===== 服务已退出。以下是错误信息 =====
type "%LOG%"
echo.
pause
