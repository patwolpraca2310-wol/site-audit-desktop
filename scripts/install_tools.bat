@echo off
rem ===========================================================================
rem Narzedzia pomiarowe Etapow 8-9:
rem   1. npm ci: przypiete wersje Lighthouse i axe-core z package-lock.json,
rem   2. kopia axe-core do zasobow aplikacji,
rem   3. Chromium zarzadzane przez Playwright.
rem ===========================================================================
setlocal
cd /d "%~dp0.."
set "VENV_PYTHON=.venv\Scripts\python.exe"
set "EXIT_CODE=0"
set "PLAYWRIGHT_BROWSERS_PATH=%CD%\tools\ms-playwright"

if not exist "%VENV_PYTHON%" (
    echo BLAD: brak .venv. Najpierw uruchom scripts\setup_env.bat.
    set "EXIT_CODE=1"
    goto :end
)

where npm.cmd >nul 2>nul
if errorlevel 1 (
    echo BLAD: nie znaleziono npm. Zainstaluj Node.js 22.19 lub nowszy.
    set "EXIT_CODE=1"
    goto :end
)

echo [1/3] Instalowanie przypietych narzedzi Node.js ...
call npm.cmd --prefix tools\node ci
if errorlevel 1 goto :error

echo [2/3] Aktualizowanie dolaczonego axe-core ...
"%VENV_PYTHON%" scripts\update_axe.py
if errorlevel 1 goto :error

echo [3/3] Instalowanie Chromium dla Playwright ...
"%VENV_PYTHON%" -m playwright install chromium
if errorlevel 1 goto :error

echo.
echo Narzedzia pomiarowe sa gotowe.
goto :end

:error
echo.
echo BLAD: nie udalo sie przygotowac narzedzi pomiarowych.
set "EXIT_CODE=1"

:end
exit /b %EXIT_CODE%
