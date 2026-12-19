@echo off
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -m benchmarks.long_horizon_bench %*
pause
