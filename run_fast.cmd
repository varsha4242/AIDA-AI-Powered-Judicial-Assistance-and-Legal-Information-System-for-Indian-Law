@echo off
cd /d "%~dp0"
set "TRANSLATION_BACKEND=groq"
set "PRELOAD_TRANSLATION=0"
if not exist ".venv\Scripts\python.exe" (
 echo Existing environment not found. Do not delete your old project folder.
 pause
 exit /b 1
)
.venv\Scripts\python.exe app.py
pause
