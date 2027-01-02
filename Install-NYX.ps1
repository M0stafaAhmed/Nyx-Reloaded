[CmdletBinding()]
param(
    [int]$Port, [switch]$NoStart, [switch]$FromGitHub, [switch]$PrivateBackup, [string]$Tag = 'latest',
    [ValidateSet('Auto','Fresh','Migrate','GitHub','Manual')][string]$Mode = 'Auto',
    [string]$DataRoot, [string]$SourceRoot, [string]$SearchRoot, [switch]$Plan,
    [ValidateSet('CUDA','Vulkan')][string]$Backend
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'NYX requires 64-bit Windows on x64.'
}
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot/standalone/windows/tools.ps1"
if ($SourceRoot -and $SearchRoot) { throw 'Choose -SourceRoot or -SearchRoot.' }
if (($FromGitHub -or $PrivateBackup -or $Mode -eq 'GitHub') -and
    ($Plan -or $SourceRoot -or $SearchRoot -or $Mode -notin @('Auto','GitHub'))) {
    throw 'Choose one setup mode. GitHub restore cannot be combined with local migration.'
}
if ($SourceRoot) {
    $old = (Get-Item -LiteralPath $SourceRoot -Force).FullName.TrimEnd([char]92)
    if ($PSScriptRoot.StartsWith($old + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Start the installer from a new NYX checkout outside the old folder.'
    }
}
if (Test-Path -LiteralPath '.nyx') {
    if (!(Test-Path -LiteralPath '.nyx/.nyx-installer' -PathType Leaf)) {
        throw 'Existing build preserved. Extract the NYX ZIP to a fresh, short folder.'
    }
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Write-Host 'NYX | Checking NVIDIA and private setup tools. Missing tools may download.'
if ($Plan) {
    try { $env:NYX_CUDA_BUILD = Get-NyxCudaBuild -Detect }
    catch {
        Write-Warning 'GPU detection unavailable. Preview only. Setup will require a compatible NVIDIA driver.'
        $env:NYX_CUDA_BUILD = 'unknown'
    }
} else {
    $env:NYX_CUDA_BUILD = Get-NyxCudaBuild -Detect
}
$needed = if ($Plan) { @('uv') } else { @('uv','git','node') }
foreach ($name in $needed) { Install-NyxTool $name -SourceRoot $SourceRoot }
Enable-NyxTools -Preview:$Plan
$python = Initialize-NyxPython
$setup = @('-I','-B','standalone/install.py','--mode',$Mode.ToLowerInvariant())
if ($Backend) {
    $engine = if ($Backend -eq 'CUDA') { 'CUDA' } else { 'Vulkan' }
    $setup += @('--backend', $engine)
}
if ($DataRoot) { $setup += @('--data-root', $DataRoot) }
if ($SourceRoot) { $setup += @('--source-root', $SourceRoot) }
if ($SearchRoot) { $setup += @('--search-root', $SearchRoot) }
if ($Plan) { $setup += '--plan' }
if ($PSBoundParameters.ContainsKey('Port')) { $setup += @('--port', "$Port") }
if ($FromGitHub -or $PrivateBackup -or $Mode -eq 'GitHub') {
    if ($PrivateBackup) {
        Install-NyxTool 'gh'
        $env:PATH = (Split-Path (Get-NyxToolPath 'gh')) + ';' + $env:PATH
    } else {
        Write-Host 'NYX | Public download: full backup including any shared chats and settings. No GitHub sign-in.'
        $setup += '--public-data'
    }
    $setup += @('--github-release', $Tag)
}
& $python @setup
if ($LASTEXITCODE -ne 0) { throw 'NYX setup incomplete. Review the error and rerun the same launcher.' }
if ($Plan) { return }
$cfg = Get-Content -LiteralPath '.nyx/install.json' -Raw -Encoding UTF8 | ConvertFrom-Json
Write-Host "NYX | Put local .gguf models in $(Join-Path $cfg.root 'models') and choose a model in NYX."
Write-Host "NYX | Configured for http://127.0.0.1:$($cfg.port)"
Write-Host "NYX | Next time, run: & '$PSScriptRoot\Start-NYX.ps1'"
if ($NoStart) {
    $null = Initialize-NyxGguf $cfg 'Default' $env:NYX_CUDA_BUILD
    Write-Host 'NYX | Setup complete. Server start skipped by request.'
} else {
    Write-Host 'NYX | Starting the saved GGUF engine. Keep this window open.'
    & "$PSScriptRoot/Start-NYX.ps1"
}
