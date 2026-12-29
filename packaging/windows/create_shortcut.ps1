# Etap 26: tworzy skrot "Audytowanie Stron" do wydania Windows programu.
#
# Uzycie (z katalogu programu albo z dowolnego miejsca):
#   powershell -NoProfile -ExecutionPolicy Bypass -File create_shortcut.ps1 [-Target <exe>] [-Destination <folder>] [-Force]
#
# Domyslnie: program "Audytowanie Stron.exe" obok tego skryptu, skrot na pulpicie biezacego
# uzytkownika. Istniejacy skrot o tej nazwie wskazujacy INNY program nie jest nadpisywany bez
# -Force (skrot wskazujacy ten sam program jest tylko potwierdzany). Skrypt nie usuwa zadnych
# innych skrotow i nie zmienia ustawien systemu.
#
# Skrot jest zapisywany i odczytywany przez IShellLinkW (Unicode). Obiekt COM WScript.Shell uzywa
# wersji ANSI, wiec ze sciezki ze znakami spoza strony kodowej systemu (np. polskie litery przy
# stronie 1252) gubil lub zamienial znaki. Kod dziala tak samo w Windows PowerShell 5.1 i w PowerShell 7.
param(
    [string]$Target = "",
    [string]$Destination = "",
    [switch]$Force
)
$ErrorActionPreference = "Stop"
$name = "Audytowanie Stron"

if (-not ("AudytStronSkrot.ShortcutFile" -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

namespace AudytStronSkrot
{
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    internal class ShellLinkCoClass { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    internal interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int cch, IntPtr findData, uint flags);
        void GetIDList(out IntPtr pidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int cch);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int cch);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int cch);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
        void GetHotkey(out short hotkey);
        void SetHotkey(short hotkey);
        void GetShowCmd(out int showCmd);
        void SetShowCmd(int showCmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder icon, int cch, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string icon, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("0000010B-0000-0000-C000-000000000046")]
    internal interface IPersistFile
    {
        void GetClassID(out Guid classId);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string file, uint mode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string file, [MarshalAs(UnmanagedType.Bool)] bool remember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string file);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string file);
    }

    public static class ShortcutFile
    {
        public static void Create(string link, string target, string workingDirectory, string description)
        {
            IShellLinkW shell = (IShellLinkW)new ShellLinkCoClass();
            try
            {
                shell.SetPath(target);
                shell.SetWorkingDirectory(workingDirectory);
                shell.SetIconLocation(target, 0);
                shell.SetDescription(description);
                ((IPersistFile)shell).Save(link, true);
            }
            finally
            {
                Marshal.ReleaseComObject(shell);
            }
        }

        public static string ReadTarget(string link)
        {
            IShellLinkW shell = (IShellLinkW)new ShellLinkCoClass();
            try
            {
                ((IPersistFile)shell).Load(link, 0);
                StringBuilder path = new StringBuilder(32768);
                shell.GetPath(path, path.Capacity, IntPtr.Zero, 4);  // SLGP_RAWPATH
                return path.ToString();
            }
            finally
            {
                Marshal.ReleaseComObject(shell);
            }
        }
    }
}
'@
}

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

if ((Test-Path -LiteralPath $link) -and -not $Force) {
    $existingTarget = [AudytStronSkrot.ShortcutFile]::ReadTarget($link)
    if ($existingTarget -ieq $target) {
        Write-Output "Skrot juz istnieje i wskazuje ten program: $link"
        exit 0
    }
    [Console]::Error.WriteLine("Skrot $link juz istnieje i wskazuje inny program ($existingTarget). Uzyj -Force, aby go zastapic.")
    exit 2
}

[AudytStronSkrot.ShortcutFile]::Create($link, $target, (Split-Path -Parent $target), "$name - audyt stron internetowych")
Write-Output "Utworzono skrot: $link"
exit 0
