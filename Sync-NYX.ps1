[CmdletBinding()]
param(
    [string]$Root = 'D:\NYX',
    [string]$ProfilePath,
    [string]$Checkpoint,
    [string]$ChatProfile,
    [switch]$SkipProfile,
    [switch]$Plan
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot/standalone/windows/tools.ps1"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$python = Join-Path $Root 'source\Nyx-Standalone\.nyx\venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    Install-NyxTool 'uv'
    Enable-NyxManagedPython
    $python = Initialize-NyxPython
}
if (!$Plan) {
    Install-NyxTool 'gh'
    $env:PATH = (Split-Path (Get-NyxToolPath 'gh')) + ';' + $env:PATH
}
$cmd = @('-I','-B','standalone/github_sync.py','--root',$Root)
if ($ProfilePath) { $cmd += @('--profile',$ProfilePath) }
if ($Checkpoint) { $cmd += @('--checkpoint',$Checkpoint) }
if ($ChatProfile -and $SkipProfile) { throw 'Choose either -ChatProfile or -SkipProfile.' }
if ($ChatProfile) { $cmd += @('--chat-profile',$ChatProfile) }
if ($SkipProfile) { $cmd += '--skip-profile' }
if ($Plan) { $cmd += '--plan' }
& $python @cmd
if ($LASTEXITCODE -ne 0) { throw 'NYX sync incomplete. Review the error above.' }
