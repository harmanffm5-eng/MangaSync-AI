@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Existing virtual environment not found. Use run_windows.bat for a fresh setup.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m streamlit run app.py
if errorlevel 1 pause