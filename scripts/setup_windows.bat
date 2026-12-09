@echo off
rem First-time setup for Windows. Called by "Start ClipForge (Windows).bat".
cd /d "%~dp0.."
echo.
echo  Setting up ClipForge. The first time takes 5 to 10 minutes.
echo.

where winget >nul 2>nul
if errorlevel 1 (
  echo This PC is missing winget, the Windows app installer.
  echo Install "App Installer" from the Microsoft Store, then try again.
  exit /b 1
)

set "PY="
py -3.12 --version >nul 2>nul && set "PY=py -3.12"
if not defined PY (
  echo Installing Python 3.12...
  winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
  py -3.12 --version >nul 2>nul && set "PY=py -3.12"
)
if not defined PY (
  echo.
  echo Python just got installed, but this window can't see it yet.
  echo Close this window and open ClipForge again.
  exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo Installing FFmpeg...
  winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
)

if not exist .venv\Scripts\python.exe (
  echo Creating the app environment...
  %PY% -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Installing packages failed. Scroll up for the error.
  exit /b 1
)

nvidia-smi >nul 2>nul
if not errorlevel 1 (
  echo NVIDIA GPU found. Installing GPU libraries for faster transcription, about 1 GB...
  pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
)

if not exist config.yaml copy config.example.yaml config.yaml >nul
copy /y requirements.txt .venv\req.txt >nul

rem Desktop shortcut
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'ClipForge.lnk')); $s.TargetPath='%CD%\Start ClipForge (Windows).bat'; $s.WorkingDirectory='%CD%'; $s.Save()" >nul 2>nul

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo.
  echo FFmpeg got installed, but this window can't see it yet.
  echo Close this window and open ClipForge again.
  exit /b 1
)
python -m app.doctor
echo Setup done. Next time, use the ClipForge icon on your desktop.
exit /b 0
