@echo off
setlocal
cd /d "%~dp0"
echo BreathBeat Auditor - one-time dependency installation
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 py -3 -m venv .venv
    if errorlevel 1 python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m unittest -v test_auditor test_extract_fmsi test_build_kit test_audition
if errorlevel 1 goto testfailed
echo Setup and synthetic tests completed. Now run Run_Auditor.cmd.
pause
exit /b 0
:failed
echo Setup failed. Install 64-bit Python 3.11 or 3.12 from python.org and retry.
pause
exit /b 1

:testfailed
echo Dependencies installed, but synthetic tests failed. See the traceback above; report it before scanning.
pause
exit /b 1
