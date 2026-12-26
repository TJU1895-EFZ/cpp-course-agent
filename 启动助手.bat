@echo off
cd /d "%~dp0"
title C++ Course Learning Assistant

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment with Python 3.12...
    py -3.12 -m venv .venv
    if errorlevel 1 goto :failed
)

if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    echo [!] .env created from .env.example - please fill in your API key and restart.
)

".venv\Scripts\python.exe" -c "import flask, langchain_openai, dotenv, rank_bm25, pypdf" 2>nul
if errorlevel 1 (
    echo [2/3] Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
    if errorlevel 1 goto :failed
)

echo [3/3] Starting local server: http://127.0.0.1:5000
echo Keep this window open while using the assistant. Press Ctrl+C to stop.
start "" /B cmd /c "timeout /t 3 >nul & start http://127.0.0.1:5000"
".venv\Scripts\python.exe" app.py
pause
exit /b 0

:failed
echo Startup failed. Please check that Python 3.12 is installed and network is available.
pause
exit /b 1
