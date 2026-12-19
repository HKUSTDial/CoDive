@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Nano-Skydive (DeepSeek-V4.1-Flash Live Vision Ready)
echo   Controls: Move Mouse = Pause ^| F9 = Resume ^| Esc x2 = Stop
echo   Commands: /mode teach ^| /mode act ^| /mode collab ^| /quit
echo ============================================================
"%~dp0.venv\Scripts\nano-skydive.exe" %*
