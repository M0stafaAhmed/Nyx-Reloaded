[CmdletBinding()]
param(
    [string]$Library = 'D:\NYX\library\AI\AI-Thinking',
    [int]$Port = 8899,
    [switch]$Restored,
    [switch]$Plain,
    [ValidateSet('Default','CUDA','Vulkan')][string]$Backend = 'Default',
    [switch]$MaxVRAM
)
$ErrorActionPreference = 'Stop'
$ConfigPath = Join-Path $PSScriptRoot '.nyx\install.json'
$Llama = 'D:\NYX\runtime\llama.cpp\llama-server.exe'
$Installed = $false
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.nyx\.nyx-installer')) {
    if (!(Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { throw 'Finish Install-NYX.cmd first.' }
    . "$PSScriptRoot/standalone/windows/tools.ps1"
    Enable-NyxTools
    $cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (!$PSBoundParameters.ContainsKey('Port')) { $Port = $cfg.port }
    if (!$Restored -and !$Plain) {
        $Installed = $true
        $Llama = if ($cfg.portableLlama) { Get-NyxToolPath 'llama' } else {
            Join-Path $cfg.root 'runtime\llama.cpp\llama-server.exe'
        }
        if (!$PSBoundParameters.ContainsKey('Library')) {
            $Library = Join-Path $cfg.root 'library\AI\AI-Thinking'
        }
    }
}
if (!$Installed -and ($Backend -ne 'Default' -or $MaxVRAM)) {
    throw 'Backend and MaxVRAM apply to an installed NYX session only. Omit -Plain and -Restored.'
}
$Python = Join-Path $PSScriptRoot '.nyx\venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Run Install-NYX.cmd or build NYX first.'
}
if ($Port -eq 8888 -or $Port -lt 1024 -or $Port -gt 65535) { throw 'Use 8899 for verification.' }
$Busy = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if ($Busy.Port -contains $Port -or ($Restored -and $Busy.Port -contains 8888)) {
    throw "NYX port unavailable. Use another port or close your existing server first."
}
if ($Installed -and !$env:NYX_UPDATE_BOOT) {
    # A fresh PowerShell process reads the selected revision after activation.
    $startArgs = @('-Backend', $Backend)
    if ($MaxVRAM) { $startArgs += '-MaxVRAM' }
    if ($PSBoundParameters.ContainsKey('Library')) { $startArgs += @('-Library', $Library) }
    & $Python -I -B (Join-Path $PSScriptRoot 'standalone/update_start.py') $Port @startArgs
    if ($LASTEXITCODE -ne 0) { throw "NYX launcher exited with code $LASTEXITCODE" }
    return
}
$env:NYX_CUDA_BUILD = 'cu126'
if ($Installed -or (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.nyx/.nyx-installer'))) {
    $env:NYX_CUDA_BUILD = Get-NyxCudaBuild
}
$CudaRoot = Join-Path $PSScriptRoot ".nyx\venv-$env:NYX_CUDA_BUILD"
$Ready = Join-Path $CudaRoot '.nyx-ready'
if (!$Plain) {
    # Existing CPU-only installations get a separate CUDA environment on first use.
    # Every assisted start must pass a real kernel check before opening Studio.
    & $Python -I -B (Join-Path $PSScriptRoot 'standalone\setup_cuda.py')
    if ($LASTEXITCODE -ne 0) { throw 'CUDA check failed. NYX was not started.' }
    if (!(Test-Path -LiteralPath $Ready -PathType Leaf)) { throw 'Missing CUDA verification.' }
}
if (Test-Path -LiteralPath $Ready -PathType Leaf) {
    $Python = Join-Path $CudaRoot 'Scripts\python.exe'
    if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Missing CUDA environment.' }
}
$ModeArgs = @('--plain')
if (!$Plain) {
    if ($Installed -and !$cfg.checkpoint) {
        Write-Host 'NYX | Setup mode. Guided chat is OFF. Rerun Install-NYX.cmd to add your data.'
    } else {
        $ModeArgs = @('--library', $Library)
    }
    if ($Backend -ne 'Default') {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        if ($Backend -eq 'CUDA') {
            $existing = if (!$cfg.portableLlama) { $Llama }
            $Llama = Get-NyxLlamaCuda $env:NYX_CUDA_BUILD $existing
        } else {
            Install-NyxTool 'llama'
            $Llama = Get-NyxToolPath 'llama'
        }
    }
    if ($MaxVRAM) {
        Write-Host 'NYX | Prometheus only: maximum GPU budget and automatic host overflow for this session.'
        $ModeArgs += '--prometheus-max-vram'
    }
    $ModeArgs += @('--llama-server', $Llama)
    if ($Installed) {
        $ModeArgs += @('--data-root', $cfg.root)
        if ($cfg.checkpoint) { $ModeArgs += @('--checkpoint', $cfg.checkpoint) }
    }
}
if ($Restored) {
    if ($Plain) { throw 'Plain tests must use the disposable profile.' }
    $ModeArgs += '--restored'
}
Write-Host "NYX | http://127.0.0.1:$Port"
& $Python -I (Join-Path $PSScriptRoot 'standalone\launch.py') --port $Port @ModeArgs
if ($LASTEXITCODE -ne 0) { throw "NYX exited with code $LASTEXITCODE" }
