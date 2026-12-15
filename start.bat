@echo off
setlocal

REM Parker startup script for running without Docker.
REM Sets up a virtual environment, installs dependencies, creates .env on the
REM first run, updates the database and starts the server.

cd /d "%~dp0"
echo Starting Parker...
echo.

REM Prefer the Python launcher, then python on PATH
set "PYTHON="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3"
if defined PYTHON goto :check_version
python --version >nul 2>&1
if not errorlevel 1 set "PYTHON=python"
if defined PYTHON goto :check_version
echo Python is not installed. Please install Python 3.10 or newer from https://www.python.org/downloads/
goto :fail

:check_version
%PYTHON% -c "import sys; sys.exit(sys.version_info < (3, 10))"
if errorlevel 1 (
    echo Parker needs Python 3.10 or newer.
    goto :fail
)

REM Older versions of this script used venv\, so keep using it if it's there.
set "VENV=.venv"
if not exist ".venv\" if exist "venv\" set "VENV=venv"

if exist "%VENV%\" goto :install
echo Creating virtual environment in %VENV%...
%PYTHON% -m venv "%VENV%"
if errorlevel 1 goto :fail

:install
set "PY=%VENV%\Scripts\python.exe"
echo Installing dependencies...
"%PY%" -m pip install --quiet --upgrade pip
"%PY%" -m pip install --quiet -r requirements.txt
if errorlevel 1 goto :fail

if exist ".env" goto :migrate
copy .env.example .env >nul
"%PY%" -c "import re, secrets, pathlib; p = pathlib.Path('.env'); p.write_text(re.sub(r'(?m)^SECRET_KEY=.*$', 'SECRET_KEY=' + secrets.token_hex(32), p.read_text()))"
if errorlevel 1 goto :fail
echo.
echo Created .env with a new SECRET_KEY.
echo Before starting Parker, open .env and set:
echo   INITIAL_ADMIN_PASSWORD  password for the first admin account (at least 8 characters)
echo   COMICS_PATH             the folder that holds your comics, such as D:\Comics
echo Then run this script again.
echo.
pause
exit /b 0

:migrate
if not exist storage\database mkdir storage\database
if not exist storage\cache mkdir storage\cache
if not exist storage\cover mkdir storage\cover
if not exist storage\avatars mkdir storage\avatars
if not exist storage\logs mkdir storage\logs

echo Updating the database...
"%PY%" -m alembic upgrade head
if errorlevel 1 goto :fail

echo.
echo Parker is starting at http://localhost:8000
echo Press Ctrl+C to stop the server
echo.

"%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
exit /b 0

:fail
echo.
echo Parker did not start. See the message above.
pause
exit /b 1
