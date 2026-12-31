[CmdletBinding()]
param([int]$Port, [switch]$NoStart, [switch]$FromGitHub, [string]$Tag = 'latest')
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
$env:NYX_CUDA_BUILD = Get-NyxCudaBuild -Detect:$FromGitHub
foreach ($name in @('uv','git','node')) { Install-NyxTool $name }
Enable-NyxTools
$uv = Get-NyxToolPath 'uv'
& $uv python install 3.12.16 --no-bin
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare private Python 3.12.' }
$python = & $uv python find --managed-python 3.12.16
if ($LASTEXITCODE -ne 0 -or !$python) { throw 'Managed Python missing.' }
$setup = @('-I','-B','standalone/install.py')
if ($PSBoundParameters.ContainsKey('Port')) { $setup += @('--port', "$Port") }
if ($FromGitHub) {
    Install-NyxTool 'gh'
    $env:PATH = (Split-Path (Get-NyxToolPath 'gh')) + ';' + $env:PATH
    $setup += @('--github-release', $Tag)
}
& $python @setup
if ($LASTEXITCODE -ne 0) { throw 'NYX setup incomplete. Review the error and rerun the same launcher.' }
$cfg = Get-Content -LiteralPath '.nyx/install.json' -Raw -Encoding UTF8 | ConvertFrom-Json
if ($cfg.portableLlama) { Install-NyxTool 'llama' }
Write-Host "NYX | Configured for http://127.0.0.1:$($cfg.port)"
if (!$NoStart) { & "$PSScriptRoot/Start-NYX.ps1" }
