; Instalator Windows programu „Audytowanie Stron” (Inno Setup 6, wersja 2.8.0).
;
; Budowa: .venv\Scripts\python.exe scripts\build_installer.py
; (skrypt przekazuje definicje AppVersion, DistDir, OutputDir, OutputName, IconFile i MaxDirLength
; po sprawdzeniu gotowego katalogu dist\Audytowanie Stron).
;
; Instalator zawiera wyłącznie pliki programu. Nie zawiera i nie zapisuje kluczy API, historii,
; ustawień ani dzienników: klucze AI są w Menedżerze poświadczeń Windows danego użytkownika i
; danego komputera, a dane programu w %LOCALAPPDATA%\AudytowanieStronPublic. Instalacja, aktualizacja
; i odinstalowanie nie zmieniają ani kluczy, ani danych – na nowym komputerze program startuje
; bez kluczy i każdy użytkownik wpisuje własne w Ustawienia → AI i API.

#ifndef AppVersion
  #error Uruchom budowę przez scripts\build_installer.py (brak definicji AppVersion).
#endif

#define AppName "Audytowanie Stron"
#define AppExe "Audytowanie Stron.exe"
#define PublicInstallName "Audytowanie Stron (Public)"

[Setup]
AppId={{E2DF6EDE-61B5-4285-A9BF-821F4F99DDCD}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription=Instalator programu {#AppName}
; Instalacja dla bieżącego użytkownika – bez uprawnień administratora (Windows 10 i 11, 64-bit).
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#PublicInstallName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#PublicInstallName}
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[Messages]
FinishedLabel=Program [name] został zainstalowany. Klucze API nie są częścią instalacji – aby korzystać z analizy AI, wpisz własne klucze w Ustawienia → AI i API.

[Tasks]
Name: "startmenuicon"; Description: "Skrót w menu Start"; GroupDescription: "Skróty:"
Name: "desktopicon"; Description: "Skrót na pulpicie"; GroupDescription: "Skróty:"

[Files]
; Cały katalog wydania (tryb katalogowy PyInstaller) – bez skryptów tworzenia skrótu z wersji
; przenośnej (skróty tworzy instalator).
Source: "{#DistDir}\*"; DestDir: "{app}"; Excludes: "Utworz skrot na pulpicie.bat,create_shortcut.ps1"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#PublicInstallName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: startmenuicon
Name: "{autodesktop}\{#PublicInstallName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Uruchom {#AppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
// Najgłębsze pliki programu (Lighthouse, Chromium) mają ok. 168 znaków względem katalogu
// programu – bez obsługi długich ścieżek Windows cała ścieżka nie może przekroczyć 260 znaków.
function DirTooLong(const Dir: String): Boolean;
begin
  Result := Length(RemoveBackslashUnlessRoot(Dir)) > {#MaxDirLength};
end;

function DirTooLongMessage(const Dir: String): String;
begin
  Result := 'Ścieżka katalogu programu jest za długa (' + IntToStr(Length(Dir)) +
    ' znaków, najwyżej {#MaxDirLength}). Wybierz krótszą, np. C:\Programy\Audytowanie Stron.';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and DirTooLong(WizardDirValue) then
  begin
    MsgBox(DirTooLongMessage(WizardDirValue), mbError, MB_OK);
    Result := False;
  end;
end;

// Prevent installing over an existing executable from another edition.
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // Także w instalacji cichej (/SILENT, /VERYSILENT), w której strony kreatora są pomijane.
  if DirTooLong(ExpandConstant('{app}')) then
    Result := DirTooLongMessage(ExpandConstant('{app}'))
  else if FileExists(ExpandConstant('{app}\{#AppExe}')) and
          not FileExists(ExpandConstant('{app}\public-edition.txt')) then
    Result := 'Ten katalog zawiera inne wydanie programu. Wybierz odrębny katalog.'
  else
    Result := '';
end;
