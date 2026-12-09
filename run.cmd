@echo off
rem Run main.py (or any script you pass) with this project's virtual environment.
if "%~1"=="" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0main.py"
) else (
  "%~dp0.venv\Scripts\python.exe" %*
)
