@echo off
rem Business Agent — starts the web app and opens it in your browser.
rem Keep this window open while you use the app; close it to stop the app.
cd /d "%~dp0"
start "" cmd /c "timeout /t 5 >nul & start http://localhost:8501"
"..\venv\Scripts\python.exe" -m streamlit run app\app.py
pause
