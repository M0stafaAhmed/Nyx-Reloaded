[CmdletBinding()]
param(
    [string]$Root = 'D:\NYX\source\Nyx-R4-native-01',
    [string]$Registry = (Join-Path $PSScriptRoot 'nyx_catalog.json'),
    [string]$Methods,
    [string]$Replay,
    [switch]$Chat,
    [switch]$SyncLibrary,
    [string]$LibraryRoot = 'D:\NYX\library\AI',
    [string]$ThinkingRoot,
    [ValidateSet('original','title','description')][string]$Mode = 'original',
    [string]$Python = "$env:USERPROFILE\.unsloth\studio\unsloth_studio\Scripts\python.exe",
    [int]$Port = 8888
)
$ErrorActionPreference = 'Stop'
if (!$ThinkingRoot) { $ThinkingRoot = Join-Path $LibraryRoot 'AI-Thinking' }
if ($SyncLibrary) {
    New-Item -ItemType Directory -Force -Path $LibraryRoot | Out-Null
    $FailedRepos = @()
    foreach ($Name in @('AI-Thinking','AI-Brain','AI-Continuity','Coding-Brain','Coding-Thinking','Coding-Chats','Coding-Work')) {
        $Target = Join-Path $LibraryRoot $Name
        $Url = "https://github.com/M0stafaAhmed/$Name.git"
        Write-Host "Syncing $Name"
        if (!(Test-Path -LiteralPath $Target)) {
            git clone -- $Url $Target
        } elseif (Test-Path -LiteralPath (Join-Path $Target '.git')) {
            $Origin = git -C $Target remote get-url origin
            if ($Origin -notin @($Url, $Url.Substring(0,$Url.Length-4), "git@github.com:M0stafaAhmed/$Name.git")) {
                Write-Warning "Unexpected origin in $Target. Left untouched."
                $FailedRepos += $Name
                continue
            }
            git -C $Target pull --ff-only
        } else {
            Write-Warning "Existing folder is not a checkout. Left untouched: $Target"
            $FailedRepos += $Name
            continue
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Sync failed for $Name"
            $FailedRepos += $Name
        }
    }
    if ($FailedRepos.Count) { Write-Warning ("Not synced: " + ($FailedRepos -join ', ')) }
    else { Write-Host "All seven repositories synced in $LibraryRoot" }
    if (!$Chat) { return }
}
$Backend = Join-Path $Root 'studio\backend'
$Frontend = Join-Path $Root 'studio\frontend\dist'
foreach ($File in @($Python,$Registry,"$Backend\run.py","$Frontend\index.html")) {
    if (!(Test-Path -LiteralPath $File -PathType Leaf)) { throw "Missing file $File" }
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Stop Studio on port $Port before updating."
}
$Options = @("$PSScriptRoot\stage.py",$Root,'--upgrade','--registry',$Registry)
if (!$Methods) { $Methods = Join-Path (Split-Path -Parent (Resolve-Path -LiteralPath $Registry).Path) 'methods.json' }
if ($Mode -eq 'description') { $Options += @('--methods',$Methods) }
if ($Replay) {
    if ($Mode -ne 'description') { throw 'Use -Mode description with -Replay' }
    $Options += @('--replay',$Replay)
}
if ($Chat) { $Options += '--chat' }
& $Python @Options
if ($LASTEXITCODE -ne 0) { throw 'NYX catalog configuration failed. Studio was not started.' }
$env:NYX_R4_NATIVE = '1'
$env:NYX_R4_MODE = $Mode
$env:PYTHONPATH = "$Root;$Backend;$(Split-Path -Parent $PSScriptRoot)"
$env:NYX_STUDIO_ROOT = $Root
$env:NYX_METHOD_REPO = $ThinkingRoot
$env:NYX_CHAT = if ($Chat) { '1' } else { '0' }
$env:UNSLOTH_STUDIO_MAX_EXCEPTION_CHARS = '30000'
Push-Location $Backend
try {
    Write-Host "NYX mode $Mode on http://127.0.0.1:$Port"
    & $Python .\run.py --host 127.0.0.1 --port $Port --frontend $Frontend
    if ($LASTEXITCODE -ne 0) { throw "Studio exited with $LASTEXITCODE" }
} finally {
    Pop-Location
}
