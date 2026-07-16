$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  MediaPro Plus (PWA + Stream)" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

if (-not (Test-Path "venv")) {
    Write-Host "Creating venv..." -ForegroundColor Yellow
    python -m venv venv
}

& .\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip --quiet
pip install -r requirements.txt

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "WARNING: FFmpeg not on PATH (needed for MP3/trim)." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Open: http://127.0.0.1:5000" -ForegroundColor White
Write-Host "Phone (same Wi-Fi): http://<your-pc-ip>:5000" -ForegroundColor Gray
Write-Host ""

$env:FLASK_DEBUG = "1"
python app.py
