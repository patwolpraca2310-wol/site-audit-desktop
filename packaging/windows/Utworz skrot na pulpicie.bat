@echo off
rem ==========================================================================
rem  Tworzy na pulpicie skrot "Audytowanie Stron" do programu w tym folderze.
rem  Istniejacy skrot wskazujacy inny program nie zostanie nadpisany.
rem  Parametr -ExecutionPolicy Bypass dotyczy tylko tego jednego uruchomienia
rem  skryptu i nie zmienia ustawien systemu.
rem ==========================================================================
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1" %*
set "EXIT_CODE=%errorlevel%"
pause
exit /b %EXIT_CODE%
