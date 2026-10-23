# Cyclone AI — FastAPI Backend Startup Script
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -Path $ScriptDir

$PythonExe = Join-Path $ScriptDir "venv\Scripts\python.exe"

if (Test-Path $PythonExe) {
    Write-Host "Starting Cyclone AI FastAPI Backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
    & $PythonExe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
} else {
    Write-Error "Virtual environment python not found at: $PythonExe"
}
