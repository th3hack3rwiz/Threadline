@echo off
rem One click: prepares Python, the dashboard, Ollama + models, checks the machine, then starts Threadline.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
if errorlevel 1 pause
