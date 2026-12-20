@echo off
rem DriveSight (Tata Motors case study) — monthly refresh: downloads the new filings, files your VAHAN exports from Downloads,
rem rebuilds and checks everything, and writes a refresh report (about 5 minutes).
rem Export the VAHAN reports by hand first (the site asks for a CAPTCHA): Maker x Month, this financial year,
rem Four Wheeler and Goods Vehicle, saved to your Downloads folder.
cd /d "%~dp0"
"..\venv\Scripts\python.exe" tata_motors\refresh.py
pause
