[CmdletBinding()]
param(
    [string]$Library = 'D:\NYX\library\AI\AI-Thinking',
    [int]$Port = 8899,
    [switch]$Restored,
    [switch]$Plain
)
$ErrorActionPreference = 'Stop'
$Python = Join-Path $PSScriptRoot '.nyx\venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Build the isolated candidate first. The existing Studio Python will not be used.'
}
if ($Port -eq 8888 -or $Port -lt 1024 -or $Port -gt 65535) { throw 'Use 8899 for verification.' }
$Busy = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if ($Busy.Port -contains $Port -or ($Restored -and $Busy.Port -contains 8888)) {
    throw "A Studio port is occupied. Leave the other server alone."
}
$CudaRoot = Join-Path $PSScriptRoot '.nyx\venv-cu126'
$Ready = Join-Path $CudaRoot '.nyx-ready'
if (!$Plain) {
    # Existing CPU-only installations get a separate CUDA environment on first use.
    # Every assisted start must pass a real kernel check before opening Studio.
    & $Python -I -B (Join-Path $PSScriptRoot 'standalone\setup_cuda.py')
    if ($LASTEXITCODE -ne 0) { throw 'CUDA check failed. Studio was not started.' }
    if (!(Test-Path -LiteralPath $Ready -PathType Leaf)) { throw 'Missing CUDA verification.' }
}
if (Test-Path -LiteralPath $Ready -PathType Leaf) {
    $Python = Join-Path $CudaRoot 'Scripts\python.exe'
    if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Missing CUDA environment.' }
}
$ModeArgs = @('--plain')
if (!$Plain) {
    $ModeArgs = @('--library', $Library, '--llama-server', 'D:\NYX\runtime\llama.cpp\llama-server.exe')
}
if ($Restored) {
    if ($Plain) { throw 'Plain tests must use the disposable profile.' }
    $ModeArgs += '--restored'
}
& $Python -I (Join-Path $PSScriptRoot 'standalone\launch.py') --port $Port @ModeArgs
if ($LASTEXITCODE -ne 0) { throw "NYX exited with code $LASTEXITCODE" }
