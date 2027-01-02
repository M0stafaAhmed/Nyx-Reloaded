# Runs in an exported snapshot, with a local origin instead of fetching a published main.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
if (Test-Path -LiteralPath (Join-Path $root '.git')) { throw 'Expected a disposable export.' }
function Invoke-TestGit {
    & git -C $root -c core.longpaths=true -c user.name=NYX -c user.email=qa@example.invalid @args
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare local bootstrap source.' }
}
foreach ($channel in 'main','development') {
    if ($channel -eq 'main') {
        Invoke-TestGit init -q -b $channel
        Invoke-TestGit add -f -- .gitattributes Restore-NYX.ps1 Install-NYX.ps1 standalone native_r4 r2 studio/backend/tests/data/plan_vs_answer.jsonl
        Invoke-TestGit commit -qm 'Bootstrap fixture'
    } else {
        Invoke-TestGit switch -qc $channel
        Invoke-TestGit commit --allow-empty -qm 'Development fixture'
    }
    $revision = Invoke-TestGit rev-parse HEAD
    & (Join-Path $root 'standalone/windows/test-bootstrap.ps1') -LocalChannel $channel -Revision $revision
}
