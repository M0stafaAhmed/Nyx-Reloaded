# Exercise the published bootstrap with real MinGit, uv, managed Python and a local dataset.
# Hosted runners have no NVIDIA device. Stop at the production preview, before build.
$ErrorActionPreference = 'Stop'
$checkout = Split-Path (Split-Path $PSScriptRoot)
if (!$env:RUNNER_TEMP -or $env:GITHUB_SHA -notmatch '^[a-f0-9]{40}$') {
    throw 'Run the public bootstrap check in the Windows workflow.'
}
$base = Join-Path $env:RUNNER_TEMP ('nyx-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$old = Join-Path $base 'Earlier NYX'
$root = Join-Path $base 'NYX'
$datasets = Join-Path $old 'decision/datasets'
$dataset = Join-Path $datasets 'plan_vs_answer.jsonl'
$entry = Join-Path $base 'Restore-NYX.ps1'
$original = Get-Location
try {
    [void][IO.Directory]::CreateDirectory($datasets)
    Copy-Item -LiteralPath (Join-Path $checkout 'studio/backend/tests/data/plan_vs_answer.jsonl') -Destination $dataset
    $before = (Get-FileHash -LiteralPath $dataset).Hash
    Copy-Item -LiteralPath (Join-Path $checkout 'Restore-NYX.ps1') -Destination $entry
    foreach ($attempt in 1,2) {
        $result = & $entry -Revision $env:GITHUB_SHA -Plan -SearchRoot $base -DataRoot $root
        $result | Out-Host
        $lines = $result -join ' '
        if ($lines -notmatch 'Preview complete' -or $lines -notmatch 'Datasets and uploads: 1' -or
            !$lines.Contains($old) -or !$lines.Contains((Join-Path $root 'models'))) {
            throw "Unexpected migration result on attempt $attempt."
        }
        $target = Join-Path $root 'source/NYX-Windows'
        $pin = (Get-Content -LiteralPath (Join-Path $target 'standalone/windows/tools.json') -Raw | ConvertFrom-Json).git
        $gitDir = Join-Path $target ('.nyx-tools/git-' + $pin.sha256.Substring(0,12))
        $git = Join-Path $gitDir $pin.exe
        $head = & $git -C $target rev-parse HEAD
        if ($LASTEXITCODE -ne 0 -or $head -ne $env:GITHUB_SHA) { throw 'Wrong installed revision' }
        if ((Test-Path -LiteralPath (Join-Path $root 'decision')) -or
            (Test-Path -LiteralPath (Join-Path $target '.nyx/install.json')) -or
            (Get-FileHash -LiteralPath $dataset).Hash -ne $before) {
            throw 'Preview changed data or built the application.'
        }
    }
    & (Join-Path $PSScriptRoot 'test-resume.ps1') -GitDirectory $gitDir
    Write-Host 'PASS real bootstrap, initial discovery and second preview on the same checkout.'
} finally {
    Set-Location -LiteralPath $original.Path
    if (Test-Path -LiteralPath $base) { Remove-Item -LiteralPath $base -Recurse -Force }
}
