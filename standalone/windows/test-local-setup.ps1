# Exercise the real Windows entry point without installing packages or needing a GPU.
$ErrorActionPreference = 'Stop'
$checkout = Split-Path (Split-Path $PSScriptRoot)
foreach ($file in @('Restore-NYX.ps1', 'Start-NYX.ps1', 'Inspect-NYX.ps1', 'Export-NYX-Private.ps1', 'Install-NYX.ps1', 'standalone/windows/tools.ps1')) {
    $errorsFound = $null
    $tokens = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile(
        (Join-Path $checkout $file), [ref]$tokens, [ref]$errorsFound)
    if ($errorsFound.Count) { throw "$file failed parsing. $errorsFound" }
}
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('nyx-test-' + [guid]::NewGuid().ToString('N'))
$source = Join-Path $tmp 'arbitrary name [1]'
$target = Join-Path $tmp 'new folder'
$app = Join-Path $target 'source/NYX-Windows'
$windows = Join-Path $app 'standalone/windows'
$previous = Get-Location
try {
    [void][IO.Directory]::CreateDirectory($windows)
    [void][IO.Directory]::CreateDirectory((Join-Path $source 'models'))
    $gguf = Join-Path $source 'models/Model Q4.GGUF'
    [IO.File]::WriteAllText($gguf, 'GGUF-test')
    Copy-Item -LiteralPath (Join-Path $checkout 'Install-NYX.ps1') -Destination $app
    foreach ($folder in @('standalone','native_r4','r2')) {
        $dest = Join-Path $app $folder
        [void][IO.Directory]::CreateDirectory($dest)
        Get-ChildItem -LiteralPath (Join-Path $checkout $folder) -Filter '*.py' -File |
            Copy-Item -Destination $dest
    }
    Copy-Item -LiteralPath (Join-Path $checkout 'standalone/transfer.json') -Destination (Join-Path $app 'standalone')
    # Replace only the boot tools in the temporary checkout.
    @'
function Get-NyxCudaBuild([switch]$Detect) { return 'cu126' }
function Install-NyxTool([string]$Name, [string]$SourceRoot) {}
function Enable-NyxTools([switch]$Preview) {}
function Initialize-NyxPython { return (Get-Command python -CommandType Application | Select-Object -First 1).Source }
'@ | Set-Content -LiteralPath (Join-Path $windows 'tools.ps1') -Encoding ASCII
    $result = & (Join-Path $app 'Install-NYX.ps1') -SourceRoot $source -DataRoot $target -Plan
    if (($result -join ' ') -notmatch 'Preview complete' -or ($result -join ' ') -notmatch 'GGUF files to copy: 1') {
        throw "Missing migration preview: $result"
    }
    if ((Test-Path -LiteralPath (Join-Path $target 'models')) -or [IO.File]::ReadAllText($gguf) -ne 'GGUF-test') {
        throw 'Preview modified data.'
    }
    $discovery = & (Join-Path $app 'Install-NYX.ps1') -SearchRoot $tmp -Plan -Backend Vulkan
    if (($discovery -join ' ') -notmatch 'GGUF engine: Vulkan' -or
        !($discovery -join ' ').Contains($target) -or !($discovery -join ' ').Contains($source)) {
        throw "Discovery or backend forwarding failed: $discovery"
    }
    Write-Host 'PASS PowerShell setup argument forwarding and isolated preview'
} finally {
    Set-Location -LiteralPath $previous.Path
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
}
