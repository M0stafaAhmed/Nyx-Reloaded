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

function ConvertFrom-NyxCheckpointInput([string]$Text, [int]$Remaining) {
    # A single menu number keeps its original meaning. Preserve literal paths,
    # including existing folders with names like '1, 2' or '5-7'.
    if ($Text -notmatch '[0-9]' -or $Text -notmatch '^[0-9\s\p{P}\p{S}]+$') { return $Text }
    if ($Text -notmatch '^[0-9]+$' -and
        (Test-Path -LiteralPath $Text -PathType Container -ErrorAction SilentlyContinue)) {
        return $Text
    }

    # Accept the printed labels too, including adjacent ones like [14][5].
    $line = $Text -replace '\]\[', '] ['
    $line = $line -replace '(?<![0-9])\[([0-9]+)\](?![0-9])', '$1'
    if ($line -match '[\[\]]') { throw 'Use numbers such as 1 2 or [1] [2].' }
    # One punctuation mark or symbol, with optional spaces, or whitespace alone.
    $tokens = $line -split '\s*[\p{P}\p{S}]\s*|\s+'
    if ($tokens -contains '') { throw 'Use one separator between numbers, for example 1,2 or 1/2.' }
    if ($tokens.Count -gt $Remaining) {
        throw "You entered $($tokens.Count) numbers. Only $Remaining more needed."
    }
    $paths = foreach ($token in $tokens) {
        $index = 0
        if (![int]::TryParse($token, [ref]$index) -or $index -lt 1 -or $index -gt $choices.Count) {
            throw "Checkpoint '$token' is not on the list. Choose a listed number or enter a folder path."
        }
        $choices[$index - 1].FullName
    }
    return $paths
}

function Read-NyxComparisonPath([string]$Prompt, [string]$Kind, [string]$Value, [int]$Remaining = 1) {
    while ($true) {
        $path = $Value
        if (!$path) { $path = Read-Host $Prompt }
        if (!$path) { throw 'Cancelled.' }
        $path = $path.Trim().Trim('"').Trim("'")
        try {
            $paths = if (!$Value -and $Kind -eq 'Container') {
                ConvertFrom-NyxCheckpointInput $path $Remaining
            } else { $path }
            # Commit a line only after every folder passes validation.
            $batch = @()
            foreach ($item in $paths) {
                if (!$item -or !(Test-Path -LiteralPath $item -PathType $Kind)) {
                    throw "Cannot find $Kind at $item"
                }
                $resolved = (Get-Item -LiteralPath $item).FullName
                if ($Kind -eq 'Container' -and ($selected -contains $resolved -or $batch -contains $resolved)) {
                    throw "Checkpoint already selected: $resolved"
                }
                $batch += $resolved
            }
            return $batch
        } catch {
            if ($Value) { throw }
            Write-Warning $_.Exception.Message
            if ($Kind -eq 'Container') { Write-Host 'Nothing from this line was added. Try again.' }
        }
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
    $interactive = !$Checkpoints -or ($Checkpoints -contains $null) -or ($Checkpoints -contains '')
    if ($interactive) {
        $choices = @(Get-NyxComparisonChoices)
        for ($i = 0; $i -lt $choices.Count; $i++) {
            Write-Host ('  [{0}] {1}' -f ($i + 1), $choices[$i].Name)
        }
        if ($choices.Count -gt 1 -and !$Checkpoints) {
            Write-Host 'Enter numbers in comparison order, together or one per line.'
            Write-Host 'Use spaces or punctuation, e.g. "1 2", "1,2", "1-2", "1/2" or "[1][2]".'
            Write-Host 'You can mix separators. A dash selects just the two numbers, so 1-3 skips 2.'
        }
        Write-Host 'You can also paste one full checkpoint folder path per line.'
    }
    while ($selected.Count -lt $count) {
        $value = if ($Checkpoints) { $Checkpoints[$selected.Count] }
        $remaining = if ($Checkpoints) { 1 } else { $count - $selected.Count }
        $prompt = "$($selected.Count) of $count selected. Enter numbers or one folder path ($remaining left)"
        $selected += Read-NyxComparisonPath $prompt Container $value $remaining
    }
    if ($interactive) {
        Write-Host 'Comparison order:'
        for ($i = 0; $i -lt $selected.Count; $i++) {
            Write-Host ('  {0}. {1}' -f ($i + 1), $selected[$i])
        }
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
