@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Setup_Auditor.cmd first.
    pause
    exit /b 1
)
echo Start at a comfortable monitor level. Auditions are level-matched previews only.
echo Your choices are saved automatically.
if exist "F:\MORPHBREATH\BREATHBEAT_audit\candidates.json" if exist "F:\MORPHBREATH\BREATHBEAT\." (
    ".venv\Scripts\python.exe" -X utf8 audition.py --archive "F:\MORPHBREATH\BREATHBEAT"
    goto done
)
".venv\Scripts\python.exe" -X utf8 audition.py
:done
if errorlevel 1 echo Audition stopped with an error. Saved choices remain.
pause
