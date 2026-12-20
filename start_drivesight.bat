@echo off
rem DriveSight (Tata Motors case study) — starts the web app and opens it in your browser.
rem Keep this window open while you use the app; close it to stop the app.
rem (The grocery Business Agent is a separate app: start_app.bat. Both can run at the same time.)
cd /d "%~dp0"
start "" cmd /c "timeout /t 5 >nul & start http://localhost:8502"
"..\venv\Scripts\python.exe" -m streamlit run app\tata_app.py --server.port 8502
pause
