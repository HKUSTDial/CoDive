@echo off
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" -m codive --provider edge_jev %*
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel% equ 0 (
    start "" pythonw -m codive --provider edge_jev %*
    exit /b 0
)
python -m codive --provider edge_jev %*
