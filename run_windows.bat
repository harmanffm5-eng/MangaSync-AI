@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.11 -m venv .venv
  if errorlevel 1 goto :failed
)
call .venv\Scripts\activate
if errorlevel 1 goto :failed
python -m pip install --upgrade pip
if errorlevel 1 goto :failed
python -m pip install -r requirements.txt
if errorlevel 1 goto :failed
python -m streamlit run app.py
if errorlevel 1 goto :failed
goto :eof
:failed
echo.
echo Setup or launch failed. Check the error above and the README instructions.
pause
exit /b 1