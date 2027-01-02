[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Source = 'D:\NYX\source'
$Work = Join-Path $Source 'Nyx-R4-work-01'
$Export = Join-Path $Source 'Nyx-R4-native-01'
$Methods = 'D:\NYX\library\AI\AI-Thinking'
$Python = & uv python find --managed-python 3.12
if ($LASTEXITCODE -ne 0 -or !$Python) { throw 'Install managed Python 3.12 with uv first.' }
& (Join-Path $PSScriptRoot 'Backup-NYX.ps1') -Action Plan
Write-Host 'NYX | Place your .gguf files in D:\NYX\models'
foreach ($Path in @('D:\NYX\runtime\llama.cpp\llama-server.exe')) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing $Path" }
}
& git --no-optional-locks -C $Methods cat-file -e '59754cc741c754d0399803a213f18ca08e26ac1f^{commit}'
if ($LASTEXITCODE -ne 0) { throw 'AI-Thinking is missing the pinned snapshot.' }
& git --no-optional-locks -C $Work worktree list
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect the original worktrees.' }
foreach ($Dir in Get-ChildItem -LiteralPath $Source -Directory -Force) {
    if ($Dir.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        Write-Output "Preserve redirected folder $($Dir.Name)"
        continue
    }
    if (Test-Path -LiteralPath (Join-Path $Dir.FullName '.git')) {
        Write-Output "Repository or worktree $($Dir.Name)"
        $Status = @(& git --no-optional-locks -c core.fsmonitor=false -C $Dir.FullName status --short --branch --ignored=matching --untracked-files=normal)
        if ($LASTEXITCODE -ne 0) { throw "Could not inspect $($Dir.Name)" }
        $Status | Select-Object -First 12
        if ($Status.Count -gt 12) { Write-Output "More entries preserved. Total status lines $($Status.Count)" }
    } else {
        Write-Output "Preserve separate directory $($Dir.Name)"
    }
}
& $Python -I -B (Join-Path $PSScriptRoot 'standalone\compare_export.py') $Export --worktree $Work --report-known-caches
if ($LASTEXITCODE -ne 0) { throw 'Review comparison exceptions above. No cleanup or promotion.' }
Write-Output 'Source checks passed. Keep all worktrees and extra files until acceptance.'
