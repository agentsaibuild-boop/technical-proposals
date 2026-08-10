@echo off
cd /d "%~dp0"
netstat -ano | findstr ":8501" | findstr "LISTENING"
if %errorlevel%==0 (
    echo.
    echo  The app is ALREADY running - open http://localhost:8501 in your browser.
    echo  To restart it: close the other black window first, then run this again.
    echo.
    pause
    exit /b
)
echo Starting Technical Proposals Agent...
echo Do NOT close this window while working - it is the server.
.venv\Scripts\python.exe -m streamlit run app.py
pause
