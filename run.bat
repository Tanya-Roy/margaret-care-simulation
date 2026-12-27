@echo off
setlocal
cd /d "%~dp0"

set PY=python
where py >nul 2>nul && set PY=py

if not exist ".venv" (
  echo Setting up once - this takes a minute...
  %PY% -m venv .venv || goto :fail
)

call .venv\Scripts\activate.bat
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt || goto :fail

if not exist ".env" (
  copy .env.example .env >nul
  echo.
  echo No .env file found. A settings file has been created next to this one.
  echo Open it, paste your Groq API key after GROQ_API_KEY=, save it, then run this again.
  echo.
  pause
  exit /b 1
)

python app.py
exit /b 0

:fail
echo.
echo Setup failed. Check that Python 3.10 or newer is installed and that you are online.
pause
