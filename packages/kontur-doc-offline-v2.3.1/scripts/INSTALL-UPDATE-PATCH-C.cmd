@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-update-patch.ps1" -Root "C:\ProgramData\KonturNativeOCR" -Data "C:\ProgramData\KonturNativeOCRData"
pause
