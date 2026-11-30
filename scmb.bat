@echo off
rem Launcher for SCMB on Windows. Keeps a console open so you can see any errors.
python "%~dp0scmb.py" %*
if errorlevel 1 pause
