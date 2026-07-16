@echo off
title MediaPro Plus
cd /d "%~dp0"

if not exist venv (
    python -m venv venv
)
call venv\Scripts\activate.bat
python -m pip install --upgrade pip --quiet
pip install -r requirements.txt

echo.
echo Open: http://127.0.0.1:5000
echo.
set FLASK_DEBUG=1
python app.py
pause
