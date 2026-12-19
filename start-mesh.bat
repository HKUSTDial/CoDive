@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m nano_skydive.main --mesh %*
) else (
    python -m nano_skydive.main --mesh %*
)
