[CmdletBinding()]
param(
    [ValidateSet('Plan','Backup','Verify','Restore','Prepare')]
    [string]$Action = 'Plan',
    [string]$Snapshot,
    [switch]$Candidate,
    [switch]$IncludeModels,
    [switch]$StudioStopped
)
$ErrorActionPreference = 'Stop'
if (($Action -in 'Verify','Restore') -ne [bool]$Snapshot) {
    throw 'Specify -Snapshot only for Verify or Restore, using the printed snapshot ID.'
}
if (($Candidate -or $IncludeModels) -and $Action -in 'Verify','Restore') {
    throw 'Verify and Restore use the contents of the specified snapshot.'
}
if ($Action -eq 'Prepare' -and $Candidate) { throw 'Prepare copies the original only.' }
if ($Action -in 'Backup','Prepare','Restore') {
    if (!$StudioStopped) { throw 'Close both Studios and training. Then pass -StudioStopped.' }
    $Busy = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($Busy.Port -contains 8888 -or $Busy.Port -contains 8899) {
        throw 'Port 8888 or 8899 is still in use. No process was stopped.'
    }
}
$Python = Join-Path $PSScriptRoot '.nyx\venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
    $Python = & uv python find --managed-python 3.12
    if ($LASTEXITCODE -ne 0 -or !$Python) { throw 'Install managed Python 3.12 with uv first.' }
}
$Options = @($Action.ToLowerInvariant())
if ($Snapshot) { $Options += @('--snapshot', $Snapshot) }
if ($Candidate) { $Options += '--candidate' }
if ($IncludeModels) { $Options += '--large' }
& $Python -I -B (Join-Path $PSScriptRoot 'standalone\recovery.py') @Options
if ($LASTEXITCODE -ne 0) { throw "NYX recovery failed ($LASTEXITCODE). Keep originals and inspect the error." }
