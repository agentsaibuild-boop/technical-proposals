@echo off
cd /d "%~dp0"
netstat -ano | findstr ":8501" | findstr "LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo.
    echo  The app is ALREADY running - open http://localhost:8501 in your browser.
    echo  To restart it: close the other black window first, then run this again.
    echo.
    pause
    exit /b
)
set SIMULATION_MODE=1
echo ============================================================
echo  SIMULATION MODE - all AI answers are simulated locally.
echo  Every button is FREE ($0.00). Text quality is NOT real -
echo  this tests the process, not the writing.
echo ============================================================
echo Do NOT close this window while working - it is the server.
.venv\Scripts\streamlit run app.py
pause
