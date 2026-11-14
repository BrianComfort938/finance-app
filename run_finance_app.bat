@echo off
setlocal
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
    echo First run: creating the Python environment ^(this takes a few minutes^)...
    python -m venv venv || (echo Python was not found. Install Python 3 from python.org and tick "Add to PATH". & pause & exit /b 1)
    venv\Scripts\python.exe -m pip install --upgrade pip
    venv\Scripts\python.exe -m pip install -r requirements.txt || (echo Package install failed. & pause & exit /b 1)
    venv\Scripts\python.exe -m playwright install chromium
)
start "" venv\Scripts\pythonw.exe main.py
