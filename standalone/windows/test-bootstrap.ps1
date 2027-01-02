# Exercise the published bootstrap with real MinGit, uv, managed Python and a local dataset.
# Hosted runners have no NVIDIA device. Stop at the production preview, before build.
param([ValidateSet('main','development')][string]$LocalChannel, [string]$Revision = $env:GITHUB_SHA)
$ErrorActionPreference = 'Stop'
$checkout = Split-Path (Split-Path $PSScriptRoot)
$scratch = if ($LocalChannel) { [IO.Path]::GetTempPath() } else { $env:RUNNER_TEMP }
if (!$scratch -or $Revision -notmatch '^[a-f0-9]{40}$') {
    throw 'Pass the local fixture revision or use the published revision check.'
}
$base = Join-Path $scratch ('nyx-' + [guid]::NewGuid().ToString('N').Substring(0,8))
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
    $options = @{}
    if ($LocalChannel) {
        $url = [uri]::new($checkout, [UriKind]::Absolute).AbsoluteUri
        $script = [IO.File]::ReadAllText($entry)
        $script = $script -replace '(?m)^\$url = ''[^'']+''', ("`$url = '" + $url + "'")
        [IO.File]::WriteAllText($entry, $script)
        $options.Channel = $LocalChannel
    }
    foreach ($attempt in 1,2) {
        $result = & $entry @options -Revision $Revision -Plan -SearchRoot $base -DataRoot $root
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
        if ($LASTEXITCODE -ne 0 -or $head -ne $Revision) { throw 'Wrong installed revision' }
        if ($LocalChannel -and (& $git -C $target branch --show-current) -cne $LocalChannel) {
            throw 'Unexpected installed channel.'
        }
        if ((Test-Path -LiteralPath (Join-Path $root 'decision')) -or
            (Test-Path -LiteralPath (Join-Path $target '.nyx/install.json')) -or
            (Get-FileHash -LiteralPath $dataset).Hash -ne $before) {
            throw 'Preview changed data or built the application.'
        }
    }
    & (Join-Path $PSScriptRoot 'test-resume.ps1') -GitDirectory $gitDir @options
    Write-Host 'PASS real bootstrap, initial discovery and second preview on the same checkout.'
} finally {
    Set-Location -LiteralPath $original.Path
    if (Test-Path -LiteralPath $base) { Remove-Item -LiteralPath $base -Recurse -Force }
}
