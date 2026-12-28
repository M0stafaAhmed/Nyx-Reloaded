[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$StudioSource = (Join-Path $PSScriptRoot '..\..\Nyx-Reloaded-unslothAI')
)
$ErrorActionPreference = 'Stop'
function Invoke-NyxR2Check([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $branch = git branch --show-current
    if ($LASTEXITCODE -ne 0 -or $branch -ne 'feature/r2-cognitive-path') { throw 'Expected feature/r2-cognitive-path' }
    $dirty = git status --porcelain -- r1 r2
    if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Review uncommitted R1 or R2 changes before verifying this revision.' }
    Invoke-NyxR2Check git @('rev-parse', 'HEAD')
    Invoke-NyxR2Check $Python @('-c','import sys,fastapi,httpx; print(sys.executable,sys.version); sys.exit(sys.version_info < (3,12))')
    Invoke-NyxR2Check node @('--version')
    Invoke-NyxR2Check $Python @('-B','-m','unittest','discover','-s','r1','-v')
    Invoke-NyxR2Check $Python @('-B','-m','unittest','discover','-s','r2','-v')
    $target = Join-Path (Split-Path -Parent (Get-Location).Path) ("Nyx-R2A-" + [guid]::NewGuid().ToString("N"))
    Write-Host "Fresh verification directory $target"
    Invoke-NyxR2Check $Python @('-B','-m','r2.overlay',$StudioSource,$target)
    Invoke-NyxR2Check $Python @('-B','-m','r2.verify_stage',$target)
    Write-Host 'R2-A component checks passed. Studio build, browser, real weights and R5 remain separate.'
} finally {
    Pop-Location
}
