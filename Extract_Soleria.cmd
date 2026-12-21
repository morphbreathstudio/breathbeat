@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Setup_Auditor.cmd first so the required Python packages are installed.
    pause
    exit /b 1
)
echo Select the Soleria African Percussion library folder.
echo The extractor creates _extracted_wav inside it. Source FMSI files are not edited.
".venv\Scripts\python.exe" extract_fmsi.py
if errorlevel 1 (
    echo Review the messages above and fmsi_extraction_manifest.json for any skipped files.
) else (
    echo Extraction completed. Run Run_Auditor.cmd and scan the master sample collection.
)
pause
