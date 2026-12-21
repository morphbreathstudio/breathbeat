@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Setup_Auditor.cmd first.
    pause
    exit /b 1
)
echo Select the master folder containing all of the extracted sample packs.
echo Reports and optional audition WAVs are saved beside the source folder.
choice /M "Generate local matched-level audition reels as well"
if errorlevel 2 (
    ".venv\Scripts\python.exe" auditor.py scan
) else (
    ".venv\Scripts\python.exe" auditor.py scan --reels
)
if errorlevel 1 echo Audit encountered an error. See the message above.
pause
