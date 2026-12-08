@echo off
rem One click install: Python 3.12 + packages, dashboard build, .env with your keys, optional embedding model,
rem desktop shortcuts. Works without Python installed (uv provides it). Options: --yes (no questions)
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if %errorlevel%==0 ( uv run --no-project --python 3.12 setup.py %* & goto done )
where py >nul 2>nul
if %errorlevel%==0 ( py -3 setup.py %* & goto done )
echo Installing uv (Python manager from astral.sh) ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
uv run --no-project --python 3.12 setup.py %*
:done
set rc=%errorlevel%
if "%~1"=="" pause
exit /b %rc%
