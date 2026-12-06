@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 青禾智服 - 跑评估

set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

echo.
echo   正在跑 64 条评估用例（正常 / 边界 / 对抗 / 多轮 / 知识）...
echo.

if exist "%PY%" (
  "%PY%" bot.py --eval
) else (
  python bot.py --eval
)

echo.
echo   结果已写入 logs\turns.jsonl。
echo   失败用例在网页 http://127.0.0.1:8765/#logs 的「待标注」里复盘。
pause
