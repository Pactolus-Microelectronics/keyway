@echo off
cd /d "%~dp0"
py keyway.py break --slow %*
pause
