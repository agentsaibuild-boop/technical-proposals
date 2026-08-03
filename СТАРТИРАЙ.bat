@echo off
cd /d "%~dp0"
echo Starting Technical Proposals Agent...
echo Do NOT close this window while working - it is the server.
.venv\Scripts\streamlit run app.py
pause
