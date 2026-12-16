@echo off
REM Create the demo account inside the THROWAWAY sqlite database only.
set DB_ENGINE=sqlite
set DB_FILE=%TEMP%\safenest-demo\demo.db
set MEDIA_ROOT=%TEMP%\safenest-demo\media
set SAFENEST_NO_TUNNEL=1
call "%~dp0demo_keys.bat"
cd /d "D:\AI PRO\finmate-react\backend"
venv\Scripts\python.exe create_admin.py "Priya Sharma" priya@example.com "DemoHouse#2026"
