@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
python -m pip install -r requirements-translation.txt
if errorlevel 1 exit /b 1
python check_setup.py --translation
