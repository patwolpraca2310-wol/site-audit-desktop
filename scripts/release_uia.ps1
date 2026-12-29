# Etap 27: sterowanie oknem gotowego programu przez Windows UI Automation (test akceptacyjny).
#
# Uzycie: powershell -NoProfile -ExecutionPolicy Bypass -File release_uia.ps1 -ProcessId <pid>
#         -Steps <plik.json> -Output <wynik.json>
#
# Kroki (JSON, UTF-8): wait_window, texts, click, wait_title, wait_text, set_edit, wait_top,
# close_top, close. Skrypt tylko czyta i klika elementy okien wskazanego procesu (bez myszy i
# klawiatury), nie zmienia ustawien systemu. Okien systemowych (np. "Zapisz jako") nie obsluguje.
param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    [Parameter(Mandatory = $true)][string]$Steps,
    [Parameter(Mandatory = $true)][string]$Output
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
$CT = [System.Windows.Automation.ControlType]

function Get-MainWindow {
    $condition = New-Object System.Windows.Automation.PropertyCondition($AE::ProcessIdProperty, $ProcessId)
    $windows = $AE::RootElement.FindAll($Scope::Children, $condition)
    foreach ($window in $windows) {
        if ($window.Current.ClassName -eq "MainWindow") { return $window }
    }
    if ($windows.Count -gt 0) { return $windows[0] }
    return $null
}

function Find-Windows([string]$contains) {
    $found = @()
    $processCondition = New-Object System.Windows.Automation.PropertyCondition($AE::ProcessIdProperty, $ProcessId)
    foreach ($candidate in $AE::RootElement.FindAll($Scope::Children, $processCondition)) {
        if ($candidate.Current.Name.Contains($contains)) { $found += $candidate }
        $windowCondition = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $CT::Window)
        foreach ($child in $candidate.FindAll($Scope::Descendants, $windowCondition)) {
            if ($child.Current.Name.Contains($contains)) { $found += $child }
        }
    }
    return $found
}

function Get-All($root) {
    return $root.FindAll($Scope::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
}

function Find-Element($root, [string]$name, [string]$type, [string]$automationId) {
    foreach ($element in (Get-All $root)) {
        $current = $element.Current
        if ($name -and $current.Name -ne $name) { continue }
        if ($automationId -and $current.AutomationId -ne $automationId) { continue }
        if ($type -and $current.ControlType.ProgrammaticName -ne "ControlType.$type") { continue }
        if ($current.IsOffscreen -and $type -ne "ListItem") { continue }
        return $element
    }
    return $null
}

function Invoke-Element($element) {
    $pattern = $null
    if ($element.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
        $pattern.Invoke(); return "invoke"
    }
    if ($element.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$pattern)) {
        $pattern.Toggle(); return "toggle"
    }
    if ($element.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
        $pattern.Select(); return "select"
    }
    throw "Element nie obsluguje klikniecia: $($element.Current.Name)"
}

function Wait-Until([scriptblock]$WaitCheck, [double]$WaitSeconds) {
    $waitDeadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $waitDeadline) {
        $waitValue = & $WaitCheck
        if ($waitValue) { return $waitValue }
        Start-Sleep -Milliseconds 200
    }
    return $null
}

$plan = Get-Content -LiteralPath $Steps -Raw -Encoding UTF8 | ConvertFrom-Json
$results = @()
foreach ($step in $plan) {
    $started = Get-Date
    $entry = [ordered]@{ op = $step.op; ok = $false }
    try {
        $timeout = 30
        if ($step.timeout) { $timeout = [double]$step.timeout }
        $window = Wait-Until { Get-MainWindow } $timeout
        if (-not $window) { throw "Brak okna programu" }
        switch ($step.op) {
            "wait_window" {
                $entry.title = $window.Current.Name
            }
            "texts" {
                $names = @()
                foreach ($element in (Get-All $window)) {
                    $type = $element.Current.ControlType.ProgrammaticName
                    if ($element.Current.Name -and -not $element.Current.IsOffscreen) {
                        $names += ("{0}|{1}" -f $type.Replace("ControlType.", ""), $element.Current.Name)
                    }
                }
                $entry.items = $names
                $entry.title = $window.Current.Name
            }
            "click" {
                $element = Wait-Until { Find-Element $window $step.name $step.type $step.id } $timeout
                if (-not $element) { throw "Nie znaleziono: $($step.name)" }
                $entry.how = Invoke-Element $element
            }
            "wait_title" {
                $title = Wait-Until { $w = Get-MainWindow; if ($w -and $w.Current.Name.Contains($step.contains)) { $w.Current.Name } } $timeout
                if (-not $title) { throw "Tytul bez: $($step.contains) (jest: $((Get-MainWindow).Current.Name))" }
                $entry.title = $title
            }
            "wait_text" {
                $found = Wait-Until {
                    foreach ($element in (Get-All (Get-MainWindow))) {
                        if ($element.Current.Name -and $element.Current.Name.Contains($step.contains)) { return $element.Current.Name }
                    }
                } $timeout
                if (-not $found) { throw "Brak tekstu: $($step.contains)" }
                $entry.text = $found
            }
            "set_edit" {
                $editCondition = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $CT::Edit)
                $index = [int]$step.index
                $edits = Wait-Until {
                    $found = @((Get-MainWindow).FindAll($Scope::Descendants, $editCondition) | Where-Object { -not $_.Current.IsOffscreen })
                    if ($found.Count -gt $index) { , $found }
                } $timeout
                if (-not $edits) { throw "Brak pola edycji nr $index" }
                $element = $edits[$index]
                $pattern = $element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
                $pattern.SetValue([string]$step.value)
                $entry.value = $pattern.Current.Value
            }
            "wait_top" {
                $top = Wait-Until { $all = @(Find-Windows $step.contains); if ($all.Count -gt 0) { $all[0] } } $timeout
                if (-not $top) { throw "Brak okna: $($step.contains)" }
                $entry.title = $top.Current.Name
            }
            "close_top" {
                $closed = 0
                foreach ($candidate in @(Find-Windows $step.contains)) {
                    $candidate.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
                    $closed++
                }
                if ($closed -eq 0) { throw "Brak okna do zamkniecia: $($step.contains)" }
                $entry.closed = $closed
            }
            "close" {
                $pattern = $window.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern)
                $pattern.Close()
            }
            default { throw "Nieznany krok: $($step.op)" }
        }
        $entry.ok = $true
    } catch {
        $entry.error = $_.Exception.Message
    }
    $entry.seconds = [math]::Round(((Get-Date) - $started).TotalSeconds, 2)
    $results += [pscustomobject]$entry
    if (-not $entry.ok -and -not $step.optional) { break }
}
$json = ConvertTo-Json -InputObject @($results) -Depth 5
[System.IO.File]::WriteAllText($Output, $json, (New-Object System.Text.UTF8Encoding($false)))
