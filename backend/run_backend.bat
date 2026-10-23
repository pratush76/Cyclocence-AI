@echo off
cd /d "%~dp0"
echo Starting Cyclone AI FastAPI Backend on http://127.0.0.1:8000 ...
if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
) else (
    echo [ERROR] Virtual environment python not found at backend\venv\Scripts\python.exe
    pause
)
