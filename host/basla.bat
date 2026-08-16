@echo off
rem Brain Ring - double-click to start. Installs pyserial if it is missing.
rem ASCII only: cmd.exe reads this file in the system codepage, and non-ASCII
rem letters here get mangled into broken commands.
cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 goto nopython

python -c "import serial" >nul 2>&1
if errorlevel 1 (
  echo pyserial qurulur...
  python -m pip install pyserial
)

python server.py
pause
exit /b 0

:nopython
echo.
echo Python tapilmadi.
echo Qur: https://www.python.org/downloads/
echo Qurarken "Add python.exe to PATH" xanasi mutleq isarelensin.
echo.
pause
exit /b 1
