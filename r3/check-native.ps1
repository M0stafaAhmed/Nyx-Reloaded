[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$StudioSource = (Join-Path $PSScriptRoot '..\..\Nyx-Reloaded-unslothAI')
)
$ErrorActionPreference = 'Stop'
function Invoke-NyxR3Check([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $branch = git branch --show-current
    if ($LASTEXITCODE -ne 0 -or $branch -ne 'feature/r3-native-tools') { throw 'Expected feature/r3-native-tools' }
    $dirty = git status --porcelain -- r1 r2 r3
    if ($LASTEXITCODE -ne 0) { throw 'git status failed' }
    if ($dirty) { $dirty | Write-Host; throw 'Review the paths above before verification.' }
    Invoke-NyxR3Check git @('rev-parse', 'HEAD')
    Invoke-NyxR3Check $Python @('-c','import sys,fastapi,httpx; print(sys.executable,sys.version); sys.exit(sys.version_info < (3,12))')
    Invoke-NyxR3Check node @('--version')
    Invoke-NyxR3Check $Python @('-B','-m','unittest','discover','-s','r1','-v')
    Invoke-NyxR3Check $Python @('-B','-m','unittest','discover','-s','r2','-v')
    $target = Join-Path (Split-Path -Parent (Get-Location).Path) ("Nyx-R3-" + [guid]::NewGuid().ToString("N"))
    Write-Host "Fresh verification directory $target"
    Invoke-NyxR3Check $Python @('-B','-m','r2.overlay',$StudioSource,$target)
    Invoke-NyxR3Check $Python @('-B','-m','r2.verify_stage',$target)
    Write-Host 'R3 routing component checks passed. Studio build, browser, real weights and R5 remain separate.'
} finally {
    Pop-Location
}
