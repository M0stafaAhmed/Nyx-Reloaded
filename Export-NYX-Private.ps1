[CmdletBinding()]
param(
    [string]$Destination,
    [string]$Checkpoint,
    [string]$Library = 'D:\NYX\library\AI\AI-Thinking',
    [string]$Model,
    [switch]$SkipGGUF
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.nyx\venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = & uv python find 3.12
    if ($LASTEXITCODE -ne 0 -or !$python) { throw 'Run on the existing Windows PC with Python 3.12.' }
}
if (!$Destination) {
    $Destination = (Read-Host 'New private folder OUTSIDE Git (e.g. E:\NYX-Private)').Trim('"')
}
if (!$Destination) { throw 'No destination selected.' }
if (!$Checkpoint) {
    $outputs = 'D:\NYX\data\studio\outputs'
    if (Test-Path -LiteralPath $outputs -PathType Container) {
        $runs = @(Get-ChildItem -LiteralPath $outputs -Directory | Where-Object {
            Test-Path -LiteralPath (Join-Path $_.FullName 'joint_head.safetensors') -PathType Leaf
        })
        for ($i = 0; $i -lt $runs.Count; $i++) { Write-Host "[$($i+1)] $($runs[$i].Name)" }
    } else { $runs = @() }
    $choice = (Read-Host 'Merged Decision checkpoint number or full folder path').Trim('"')
    if ($choice -match '^\d+$') {
        if ([int]$choice -lt 1 -or [int]$choice -gt $runs.Count) { throw 'Unknown checkpoint.' }
        $Checkpoint = $runs[([int]$choice - 1)].FullName
    } else { $Checkpoint = $choice }
}
if (!$Checkpoint) { throw 'No checkpoint selected.' }
$pack = @('-I','-B', (Join-Path $PSScriptRoot 'standalone\private_pack.py'),
          $Destination, '--library', $Library, '--checkpoint', $Checkpoint)
if (!$SkipGGUF -and !$Model) {
    $config = Join-Path $PSScriptRoot '.nyx\install.json'
    $root = if (Test-Path -LiteralPath $config -PathType Leaf) {
        (Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json).root
    } else { 'D:\NYX' }
    $folder = Join-Path $root 'models'
    Write-Host "NYX | Local .gguf models: $folder"
    $Model = (Read-Host 'Full path to the .gguf file to include [Enter to skip]').Trim('"')
    if (!$Model) { $SkipGGUF = $true }
}
if (!$SkipGGUF) { $pack += @('--gguf', $Model) }
& $python @pack
if ($LASTEXITCODE -ne 0) { throw 'Private transfer failed.' }
