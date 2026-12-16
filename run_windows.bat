@echo off
REM Munshi Box backend - Windows. Double-click this file.
cd /d "%~dp0"
if not exist .env (
  echo [ERROR] .env not found in %CD%
  echo Copy .env from the Mac munshi-box folder here, then run again.
  pause
  exit /b 1
)
set PYTHONUTF8=1
python -m pip install -r requirements.txt qrcode || (echo [ERROR] pip install failed & pause & exit /b 1)
echo.
echo ==== Put this PC's IPv4 address in munshi_cam.ino API_BASE ====
ipconfig | findstr /i "IPv4"
echo ================================================================
python app.py
pause
