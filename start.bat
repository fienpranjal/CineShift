@echo off
cd /d "%~dp0"
if not exist venv\Scripts\python.exe python -m venv venv
venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto fail
if not exist .env copy .env.example .env
venv\Scripts\python.exe seed.py || goto fail
echo Open http://localhost:5000
venv\Scripts\python.exe run.py
:fail
pause
