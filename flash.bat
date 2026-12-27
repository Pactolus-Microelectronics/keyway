@echo off
rem Builds the firmware and writes it on the board. The work is in flash.sh; this only finds Git Bash.
rem Not just "bash": on Windows that name can start Linux (WSL) instead.
cd /d "%~dp0"
set "GITBASH=%ProgramFiles%\Git\bin\bash.exe"
if not exist "%GITBASH%" for /f "delims=" %%G in ('where git 2^>nul') do if exist "%%~dpG..\bin\bash.exe" set "GITBASH=%%~dpG..\bin\bash.exe"
if not exist "%GITBASH%" (
  echo I can't find Git for Windows. Install it from https://gitforwindows.org, then try again.
  pause
  exit /b 1
)
"%GITBASH%" flash.sh %*
set "RESULT=%errorlevel%"
pause
exit /b %RESULT%
