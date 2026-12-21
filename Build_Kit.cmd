@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Setup_Auditor.cmd first.
    pause
    exit /b 1
)
echo Select the master archive, then one or more APPROVED selection CSVs.
echo Original samples will be copied without modifying audio, with new pad-based names.
echo The next available BREATHBEAT_Kit_Rxx folder is created beside the master.
".venv\Scripts\python.exe" build_kit.py
if errorlevel 1 echo Build did not complete. See error above. No original files changed.
pause
