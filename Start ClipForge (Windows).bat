@echo off
setlocal
cd /d "%~dp0"
title ClipForge
if not exist ".venv\Scripts\python.exe" goto setup
fc /b requirements.txt .venv\req.txt >nul 2>nul || goto setup
goto run

:setup
call "scripts\setup_windows.bat"
if errorlevel 1 (
  pause
  exit /b 1
)

:run
call .venv\Scripts\activate.bat
rem sites change often; a fresh yt-dlp keeps link downloads working
start /b "" python -m pip install -q --upgrade yt-dlp >nul 2>nul
python -m app.server
pause
