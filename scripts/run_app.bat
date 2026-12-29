@echo off
rem ==========================================================================
rem  Uruchamia aplikacje "Audytowanie Stron" ze srodowiska .venv.
rem  Logi sa widoczne w tym oknie konsoli i zapisywane w pliku:
rem  %LOCALAPPDATA%\AudytowanieStronPublic\logs\app.log
rem ==========================================================================
setlocal
cd /d "%~dp0.."
set "VENV_PYTHON=.venv\Scripts\python.exe"
set "PLAYWRIGHT_BROWSERS_PATH=%CD%\tools\ms-playwright"

if not exist "%VENV_PYTHON%" (
    echo Brak srodowiska .venv - najpierw uruchom: scripts\setup_env.bat
    pause
    exit /b 1
)

"%VENV_PYTHON%" main.py %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%
