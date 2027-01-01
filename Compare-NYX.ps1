# Compare local Decision checkpoints. No installation, downloads or training.
[CmdletBinding()]
param(
    [string]$CheckpointA, [string]$CheckpointB, [string]$Dataset,
    [string]$NYXRoot, [string]$Python, [switch]$AuditOnly,
    [string]$ReportDir, [string[]]$Checkpoints
)
$ErrorActionPreference = 'Stop'

function Find-NyxComparisonRoot {
    if ($NYXRoot) { return (Get-Item -LiteralPath $NYXRoot).FullName }
    $marker = 'native_r4/compare_checkpoints.py'
    if (Test-Path -LiteralPath (Join-Path $PSScriptRoot $marker) -PathType Leaf) {
        return $PSScriptRoot
    }
    # A launcher copied outside the checkout may still find an installed copy.
    $locations = @($env:NYX_HOME, "$env:USERPROFILE/NYX", 'D:/NYX', 'C:/NYX')
    $found = foreach ($base in $locations) {
        if (!$base -or !(Test-Path -LiteralPath $base -PathType Container)) { continue }
        foreach ($dir in @($base, (Join-Path $base 'source/NYX-Windows'))) {
            if (Test-Path -LiteralPath (Join-Path $dir $marker) -PathType Leaf) {
                (Get-Item -LiteralPath $dir).FullName
            }
        }
    }
    $roots = @($found | Sort-Object -Unique)
    if ($roots.Count -ne 1) {
        throw 'Run Compare-NYX.ps1 in the installed NYX checkout or specify -NYXRoot.'
    }
    return $roots[0]
}

function Get-NyxComparisonChoices {
    $config = Join-Path $NYXRoot '.nyx/install.json'
    if (!(Test-Path -LiteralPath $config -PathType Leaf)) { return }
    $install = Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json
    if (!$install.root) { return }
    $outputs = Join-Path $install.root 'data/nyx/outputs'
    if (!(Test-Path -LiteralPath $outputs -PathType Container)) { return }
    foreach ($run in (Get-ChildItem -LiteralPath $outputs -Directory | Sort-Object Name)) {
        if ((Test-Path -LiteralPath (Join-Path $run.FullName 'joint_head.safetensors') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $run.FullName 'model.safetensors') -PathType Leaf)) {
            $run
        }
    }
}

function Read-NyxComparisonPath([string]$Prompt, [string]$Kind, [string]$Value) {
    while ($true) {
        $path = $Value
        if (!$path) { $path = Read-Host $Prompt }
        if (!$path) { throw 'Cancelled.' }
        $path = $path.Trim().Trim('"').Trim("'")
        if (!$Value -and $Kind -eq 'Container' -and $path -match '^[0-9]+$') {
            $index = 0
            if (![int]::TryParse($path, [ref]$index) -or $index -lt 1 -or $index -gt $choices.Count) {
                Write-Warning 'Choose a listed number or enter a folder path.'
                continue
            }
            $path = $choices[$index - 1].FullName
        }
        $problem = "Cannot find $Kind at $path"
        if ($path -and (Test-Path -LiteralPath $path -PathType $Kind)) {
            $resolved = (Get-Item -LiteralPath $path).FullName
            if ($Kind -ne 'Container' -or $selected -notcontains $resolved) { return $resolved }
            $problem = "Checkpoint already selected: $resolved"
        }
        if ($Value) { throw $problem }
        Write-Warning $problem
    }
}

$NYXRoot = Find-NyxComparisonRoot
$worker = Join-Path $NYXRoot 'native_r4/compare_checkpoints.py'
if (!(Test-Path -LiteralPath $worker -PathType Leaf)) { throw "Update NYX first. Missing $worker" }
if (!$Python) {
    . (Join-Path $NYXRoot 'standalone/windows/tools.ps1')
    $cuda = Join-Path $NYXRoot ".nyx/venv-$(Get-NyxCudaBuild)"
    if (Test-Path -LiteralPath (Join-Path $cuda '.nyx-ready') -PathType Leaf) {
        $Python = Join-Path $cuda 'Scripts/python.exe'
    } elseif ($AuditOnly) {
        $Python = Join-Path $NYXRoot '.nyx/venv/Scripts/python.exe'
    } else {
        throw 'The NYX CUDA environment is not ready. Run Start-NYX.ps1 once, then retry.'
    }
}
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Missing NYX Python: $Python" }
$Python = (Get-Item -LiteralPath $Python).FullName
Write-Host "NYX source: $NYXRoot"
Write-Host "Python: $Python"

$selected = @()
$choices = @()
if (!$AuditOnly) {
    if ($PSBoundParameters.ContainsKey('Checkpoints')) {
        if ($CheckpointA -or $CheckpointB -or $Checkpoints.Count -lt 2) {
            throw 'Use -Checkpoints with at least two folders, or use -CheckpointA and -CheckpointB.'
        }
        $count = $Checkpoints.Count
    } elseif ($CheckpointA -or $CheckpointB) {
        $Checkpoints = @($CheckpointA, $CheckpointB)
        $count = 2
    } else {
        $count = 0
        while ($true) {
            $answer = Read-Host 'How many checkpoints do you want to compare? [2]'
            if ($null -eq $answer) { throw 'Cancelled.' }
            if (!$answer.Trim()) { $count = 2; break }
            if ([int]::TryParse($answer, [ref]$count) -and $count -ge 2) { break }
            Write-Warning 'Enter a whole number of at least 2.'
        }
    }
    if (!$Checkpoints -or !$Checkpoints[0] -or !$Checkpoints[1]) {
        $choices = @(Get-NyxComparisonChoices)
        for ($i = 0; $i -lt $choices.Count; $i++) {
            Write-Host ('  [{0}] {1}' -f ($i + 1), $choices[$i].Name)
        }
    }
    for ($i = 0; $i -lt $count; $i++) {
        $value = if ($Checkpoints) { $Checkpoints[$i] }
        $prompt = "Checkpoint $($i + 1) of $count (number or folder path)"
        $selected += Read-NyxComparisonPath $prompt Container $value
    }
}
$Dataset = Read-NyxComparisonPath 'Evaluation JSONL file (full path)' Leaf $Dataset
$arguments = @('--dataset', $Dataset)
if ($AuditOnly) {
    $arguments += '--audit-only'
} else {
    if (!$ReportDir) { $ReportDir = Join-Path $NYXRoot '.nyx/reports' }
    $arguments += @('--report-dir', $ReportDir, '--') + $selected
}
& $Python -I -X utf8 -B -u $worker @arguments
if ($LASTEXITCODE -ne 0) { throw "NYX comparison failed (exit $LASTEXITCODE). See the message above." }
