@echo off
rem The other .bat files call this one. It looks for a Python that really runs: without Python,
rem "python" and "python3" only open the Microsoft Store. removeprefix came with Python 3.9.
rem call, because pyenv-win has a python.bat, and without call cmd never comes back from it.
rem call reads its line twice, so %% keeps a folder like "100% mine" whole until the second time.
setlocal
set "PY="
for %%p in ("py -3" "python" "python3") do if not defined PY (call %%~p -c "''.removeprefix" >nul 2>nul && set "PY=%%~p")
if not defined PY (
  echo Please install Python 3.9 or newer from python.org, and try again.
  set "CODE=1"
) else (
  call %PY% "%%~dp0keyway.py" %%*
  call set "CODE=%%errorlevel%%"
)
pause
exit /b %CODE%
