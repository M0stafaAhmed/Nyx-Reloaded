# Offline test of dependency resolution. Never run the real installer or require a GPU.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/tools.ps1"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("NYX CUDA " + [guid]::NewGuid())
$NyxTools = Join-Path $tmp '.nyx-tools'
$script:LocalCuda = $false
function Test-NyxLlamaCuda([string]$Server) {
    if ($Server -eq 'existing.exe') { return $script:LocalCuda }
    return (Test-Path -LiteralPath $Server -PathType Leaf)
}
function Install-NyxTool([string]$Name) {
    if ($Name -eq 'cudart12') { throw 'Existing PyTorch DLLs were ignored' }
    if ($Name -notin @('llamaCuda12','llamaCuda13','cudart13')) { throw "Unexpected package $Name" }
    $exe = Get-NyxToolPath $Name
    $dir = Split-Path $exe
    [void][IO.Directory]::CreateDirectory($dir)
    [IO.File]::WriteAllText($exe, $Name)
    if ($Name -like 'llamaCuda*') {
        [IO.File]::WriteAllText((Join-Path $dir 'ggml-cuda.dll'), 'ggml')
    } else {
        foreach ($namePart in 'cublas','cublasLt') {
            [IO.File]::WriteAllText((Join-Path $dir "${namePart}64_13.dll"), 'cuda13')
        }
    }
}
try {
    $torch = Join-Path $tmp '.nyx/venv-cu126/Lib/site-packages/torch/lib'
    [void][IO.Directory]::CreateDirectory($torch)
    foreach ($part in 'cudart','cublas','cublasLt') {
        [IO.File]::WriteAllText((Join-Path $torch "${part}64_12.dll"), 'cuda12')
    }
    foreach ($major in '12','13','13') {
        $variant = if ($major -eq '13') { 'cu128' } else { 'cu126' }
        $path = Get-NyxLlamaCuda $variant 'existing.exe'
        if ($path -ne (Get-NyxToolPath "llamaCuda$major")) { throw 'Unexpected GGUF server' }
        $library = Join-Path (Split-Path $path) "cublasLt64_$major.dll"
        if ([IO.File]::ReadAllText($library) -ne "cuda$major") { throw 'Mismatched CUDA DLL' }
    }
    $script:LocalCuda = $true
    if ((Get-NyxLlamaCuda 'cu128' 'existing.exe') -ne 'existing.exe') { throw 'Local CUDA not reused' }
    Write-Host 'NYX | CUDA runtime resolution passed.'
} finally {
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
}
