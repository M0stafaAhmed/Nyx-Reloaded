[CmdletBinding()]
param([int]$Port, [switch]$NoStart, [switch]$FromGitHub, [switch]$PrivateBackup, [string]$Tag = 'latest')
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'NYX requires 64-bit Windows on x64.'
}
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot/standalone/windows/tools.ps1"
if (Test-Path -LiteralPath '.nyx') {
    if (!(Test-Path -LiteralPath '.nyx/.nyx-installer' -PathType Leaf)) {
        throw 'Existing build preserved. Extract the NYX ZIP to a fresh, short folder.'
    }
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$env:NYX_CUDA_BUILD = Get-NyxCudaBuild -Detect
foreach ($name in @('uv','git','node')) { Install-NyxTool $name }
Enable-NyxTools
$python = Initialize-NyxPython
$setup = @('-I','-B','standalone/install.py')
if ($PSBoundParameters.ContainsKey('Port')) { $setup += @('--port', "$Port") }
if ($FromGitHub -or $PrivateBackup) {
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
$cfg = Get-Content -LiteralPath '.nyx/install.json' -Raw -Encoding UTF8 | ConvertFrom-Json
if ($cfg.portableLlama) { Install-NyxTool 'llama' }
Write-Host "NYX | Configured for http://127.0.0.1:$($cfg.port)"
if (!$NoStart) { & "$PSScriptRoot/Start-NYX.ps1" }
