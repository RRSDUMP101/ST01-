@echo off
REM Build RRS Part List Studio for Windows -> dist\RRS Part List Studio\RRS Part List Studio.exe
cd /d "%~dp0\.."
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements-dev.txt || exit /b 1
REM Needs the Visual C++ build tools; without them the program works, its pictures take longer
python src\partlist_studio\native\build.py
pyinstaller --noconfirm packaging\partlist_studio.spec || exit /b 1
echo.
echo Done: dist\RRS Part List Studio\RRS Part List Studio.exe
