@echo off
rem ==========================================================================
rem  Przygotowanie srodowiska projektu "Audytowanie Stron".
rem   1. Tworzy srodowisko wirtualne .venv (jesli jeszcze nie istnieje).
rem   2. Instaluje zaleznosci z requirements-dev.txt (przypiete wersje).
rem   3. Instaluje aplikacje w trybie edytowalnym (pip install -e .).
rem  Mozna uruchamiac wielokrotnie - kolejne uruchomienie aktualizuje .venv.
rem ==========================================================================
setlocal
cd /d "%~dp0.."
set "VENV_PYTHON=.venv\Scripts\python.exe"
set "EXIT_CODE=0"

if exist "%VENV_PYTHON%" (
    echo [1/3] Srodowisko .venv juz istnieje - pomijam tworzenie.
) else (
    echo [1/3] Tworzenie srodowiska wirtualnego .venv ...
    where py >nul 2>nul && (py -3.12 -m venv .venv || py -3 -m venv .venv) || (python -m venv .venv)
    if not exist "%VENV_PYTHON%" goto :error
)

"%VENV_PYTHON%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo BLAD: srodowisko wymaga Python 3.11 lub nowszego (testowany jest 3.12; skrypt wybiera go przez "py -3.12", jesli jest zainstalowany).
    goto :error
)

echo [2/3] Instalowanie zaleznosci z requirements-dev.txt ...
"%VENV_PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto :error
"%VENV_PYTHON%" -m pip install -r requirements-dev.txt
if errorlevel 1 goto :error

echo [3/3] Instalowanie aplikacji w trybie edytowalnym ...
"%VENV_PYTHON%" -m pip install --no-deps -e .
if errorlevel 1 goto :error

echo.
echo Srodowisko Python jest gotowe.
echo Aby przygotowac Lighthouse, axe-core i Chromium, uruchom: scripts\install_tools.bat
echo Potem uruchom aplikacje poleceniem: scripts\run_app.bat
goto :end

:error
echo.
echo BLAD: nie udalo sie przygotowac srodowiska - sprawdz komunikaty powyzej.
set "EXIT_CODE=1"

:end
pause
exit /b %EXIT_CODE%
