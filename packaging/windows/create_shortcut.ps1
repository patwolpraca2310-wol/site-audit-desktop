# Etap 26: tworzy skrot "Audytowanie Stron" do wydania Windows programu.
#
# Uzycie (z katalogu programu albo z dowolnego miejsca):
#   powershell -NoProfile -ExecutionPolicy Bypass -File create_shortcut.ps1 [-Target <exe>] [-Destination <folder>] [-Force]
#
# Domyslnie: program "Audytowanie Stron.exe" obok tego skryptu, skrot na pulpicie biezacego
# uzytkownika. Istniejacy skrot o tej nazwie wskazujacy INNY program nie jest nadpisywany bez
# -Force (skrot wskazujacy ten sam program jest tylko potwierdzany). Skrypt nie usuwa zadnych
# innych skrotow i nie zmienia ustawien systemu.
param(
    [string]$Target = "",
    [string]$Destination = "",
    [switch]$Force
)
$ErrorActionPreference = "Stop"
$name = "Audytowanie Stron"

if (-not $Target) {
    $Target = Join-Path $PSScriptRoot "$name.exe"
}
if (-not (Test-Path -LiteralPath $Target -PathType Leaf)) {
    [Console]::Error.WriteLine("Nie znaleziono programu: $Target")
    exit 1
}
$target = (Resolve-Path -LiteralPath $Target).Path
if (-not $Destination) {
    $Destination = [Environment]::GetFolderPath("Desktop")
}
if (-not (Test-Path -LiteralPath $Destination -PathType Container)) {
    [Console]::Error.WriteLine("Nie znaleziono folderu docelowego: $Destination")
    exit 1
}
$link = Join-Path $Destination "$name (Public).lnk"
$shell = New-Object -ComObject WScript.Shell

if ((Test-Path -LiteralPath $link) -and -not $Force) {
    $existing = $shell.CreateShortcut($link)
    if ($existing.TargetPath -ieq $target) {
        Write-Output "Skrot juz istnieje i wskazuje ten program: $link"
        exit 0
    }
    [Console]::Error.WriteLine("Skrot $link juz istnieje i wskazuje inny program ($($existing.TargetPath)). Uzyj -Force, aby go zastapic.")
    exit 2
}

$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = Split-Path -Parent $target
$shortcut.IconLocation = "$target,0"
$shortcut.Description = "$name - audyt stron internetowych"
$shortcut.Save()
Write-Output "Utworzono skrot: $link"
exit 0
