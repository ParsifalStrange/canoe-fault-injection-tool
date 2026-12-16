@echo off
setlocal
cd /d "%~dp0"
set "PYTHONHOME=%~dp0runtime"
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
start "" "%~dp0runtime\pythonw.exe" -B -m app.main
