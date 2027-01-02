# Portable, per-checkout dependencies. No machine PATH changes.
$NyxTools = Join-Path (Split-Path (Split-Path $PSScriptRoot)) '.nyx-tools'
$NyxPins = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'tools.json') -Raw | ConvertFrom-Json

function Get-NyxToolPath([string]$Name) {
    $pin = $NyxPins.$Name
    $dir = Join-Path $NyxTools "$Name-$($pin.sha256.Substring(0,12))"
    return Join-Path $dir $pin.exe
}

function Install-NyxTool([string]$Name, [string]$SourceRoot) {
    $pin = $NyxPins.$Name
    $exe = Get-NyxToolPath $Name
    $dir = Join-Path $NyxTools "$Name-$($pin.sha256.Substring(0,12))"
    if (Test-Path -LiteralPath $dir) {
        if (!(Test-Path -LiteralPath $exe -PathType Leaf) -or
            (Get-Content -LiteralPath "$dir/.nyx-sha256" -Raw).Trim() -ne $pin.sha256) {
            throw "Unrecognized tool directory, preserved: $dir"
        }
        Write-Host "NYX | Reusing $Name"
        return
    }
    $cache = Join-Path $NyxTools 'downloads'
    [void][IO.Directory]::CreateDirectory($cache)
    $zip = Join-Path $cache ([IO.Path]::GetFileName($pin.url))
    $stage = Join-Path $NyxTools ([guid]::NewGuid().ToString('N'))
    $partial = "$stage.part"
    try {
        if ($SourceRoot -and !(Test-Path -LiteralPath $zip)) {
            $oldSource = Join-Path $SourceRoot 'source'
            if (Test-Path -LiteralPath $oldSource -PathType Container) {
                foreach ($folder in (Get-ChildItem -LiteralPath $oldSource -Directory)) {
                    if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
                    $old = Join-Path $folder.FullName ('.nyx-tools/downloads/' + [IO.Path]::GetFileName($zip))
                    if (Test-Path -LiteralPath $old -PathType Leaf) {
                        if ((Get-FileHash -LiteralPath $old -Algorithm SHA256).Hash -eq $pin.sha256) {
                            [IO.File]::Copy($old, $partial, $false)
                            if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $pin.sha256) {
                                throw "Archive changed while copying: $name"
                            }
                            [IO.File]::Move($partial, $zip)
                            Write-Host "NYX | Found matching local archive for $Name"
                            break
                        }
                    }
                }
            }
        }
        if (!(Test-Path -LiteralPath $zip)) {
            Write-Host "NYX | Downloading $Name"
            $ProgressPreference = 'SilentlyContinue'
            Invoke-WebRequest -UseBasicParsing -Uri $pin.url -OutFile $partial -ErrorAction Stop
            if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $pin.sha256) {
                throw "Invalid download: $Name"
            }
            [IO.File]::Move($partial, $zip)
        }
        if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $pin.sha256) {
            throw "Incorrect SHA256. Check the cached archive: $zip"
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
        $content = $stage
        if (!(Test-Path -LiteralPath (Join-Path $stage $pin.exe) -PathType Leaf)) {
            $nested = @(Get-ChildItem -LiteralPath $stage -Directory | Where-Object {
                Test-Path -LiteralPath (Join-Path $_.FullName $pin.exe) -PathType Leaf
            })
            if ($nested.Count -ne 1) { throw "Unexpected archive contents: $Name" }
            $content = $nested[0].FullName
        }
        [IO.File]::WriteAllText("$content/.nyx-sha256", $pin.sha256)
        [IO.Directory]::Move($content, $dir)
    } finally {
        foreach ($temp in @($partial, $stage)) {
            if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }
        }
    }
}

function Enable-NyxManagedPython {
    # uv rejects --python-preference (including its env form) with --managed-python.
    foreach ($key in @('UV_PYTHON_PREFERENCE','UV_NO_MANAGED_PYTHON','UV_PYTHON')) {
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }
    $env:UV_MANAGED_PYTHON = '1'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $NyxTools 'python'
    $env:UV_NO_CONFIG = '1'
}

function Initialize-NyxPython {
    $uv = Get-NyxToolPath 'uv'
    $version = '3.12.16'
    & $uv python install $version --no-bin | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "uv could not prepare NYX Python $version (exit $LASTEXITCODE)." }
    # Skip active or project virtual environments. UV_MANAGED_PYTHON limits lookup to managed installs.
    $python = & $uv python find --system $version
    if ($LASTEXITCODE -ne 0 -or !$python -or !(Test-Path -LiteralPath $python -PathType Leaf)) {
        throw "uv python find failed for $version in $env:UV_PYTHON_INSTALL_DIR (exit $LASTEXITCODE)."
    }
    return $python
}

function Enable-NyxTools([switch]$Preview) {
    $needed = if ($Preview) { @('uv') } else { @('git','node','uv') }
    $paths = foreach ($name in $needed) {
        $exe = Get-NyxToolPath $name
        if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Run Install-NYX.ps1 to prepare $name" }
        Split-Path $exe
    }
    $env:PATH = ($paths -join ';') + ';' + $env:PATH
    Enable-NyxManagedPython
    $env:UV_LINK_MODE = 'copy'
    foreach ($key in @('UV_CACHE_DIR','PYTHONPATH','PYTHONHOME','VIRTUAL_ENV','CONDA_PREFIX','NYX_LOCAL_PACKAGE_SOURCE')) {
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }
}

function Get-NyxCudaBuild([switch]$Detect) {
    # Preserve the original workstation and interrupted installs. Never swap a built venv.
    $base = Join-Path (Split-Path $NyxTools) '.nyx'
    $old = Test-Path -LiteralPath (Join-Path $base 'venv-cu126')
    $new = Test-Path -LiteralPath (Join-Path $base 'venv-cu128')
    if ($old -and $new) { throw 'Multiple CUDA environments found. Both have been preserved.' }
    if ($new) { return 'cu128' }
    if ($old -or !$Detect) { return 'cu126' }
    $smi = Get-Command nvidia-smi.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$smi) { throw 'Install the NVIDIA Windows driver, restart, then retry. nvidia-smi.exe was not found.' }
    $rows = @(& $smi.Source '--query-gpu=name,compute_cap' '--format=csv,noheader,nounits')
    if ($LASTEXITCODE -ne 0 -or !$rows.Count) { throw 'Could not query the NVIDIA GPU. Check the NVIDIA driver.' }
    $variant = 'cu126'
    foreach ($line in $rows) {
        if ($line -notmatch ',\s*(\d+)\.(\d+)\s*$') { throw "Unexpected NVIDIA GPU report: $line" }
        $major = [int]$Matches[1]
        if ($major -ge 10) { $variant = 'cu128' }
        Write-Host "NYX | NVIDIA GPU: $line"
    }
    Write-Host "NYX | Selected PyTorch build: $variant. The CUDA kernel probe still has to pass."
    return $variant
}

function Test-NyxLlamaCuda([string]$Server) {
    if (!(Test-Path -LiteralPath $Server -PathType Leaf)) { return $false }
    # PowerShell 5.1 wraps native stderr as ErrorRecords, even for normal device discovery.
    $ErrorActionPreference = 'Continue'
    $devices = @(& $Server --list-devices 2>&1)
    $exitCode = $LASTEXITCODE
    $cuda = @($devices | Where-Object { "$_" -match '^\s*CUDA[0-9]+:\s+\S' })
    if ($exitCode -ne 0 -or !$cuda.Count) {
        Write-Host "NYX | No CUDA device listed by $Server (exit $exitCode)"
        return $false
    }
    foreach ($line in $cuda) { Write-Host "NYX | GGUF $line" }
    return $true
}

function Get-NyxLlamaCuda([string]$Variant, [string]$Existing) {
    # A working local CUDA build wins. Never change the user's original runtime.
    if ($Existing -and (Test-NyxLlamaCuda $Existing)) { return $Existing }
    $major = switch ($Variant) {
        'cu128' { '13' }  # Blackwell-capable Windows build
        'cu126' { '12' }  # Keep support for older cards
        default { throw "Unknown NYX CUDA profile: $Variant" }
    }
    $name = "llamaCuda$major"
    $runtime = "cudart$major"
    Install-NyxTool $name
    $server = Get-NyxToolPath $name
    $dir = Split-Path $server
    if (!(Test-Path -LiteralPath (Join-Path $dir 'ggml-cuda.dll') -PathType Leaf)) {
        throw "Missing ggml-cuda.dll in $dir"
    }
    # Only the child needs these DLLs. Reuse a matching runtime before downloading.
    $torch = Join-Path (Split-Path $NyxTools) ".nyx/venv-$Variant/Lib/site-packages/torch/lib"
    $dlls = @("cudart64_$major.dll","cublas64_$major.dll","cublasLt64_$major.dll")
    $source = $null
    foreach ($candidate in @($dir,$torch)) {
        $missing = @($dlls | Where-Object { !(Test-Path -LiteralPath (Join-Path $candidate $_) -PathType Leaf) })
        if (!$missing.Count) { $source = $candidate; break }
    }
    if (!$source) {
        Write-Host "NYX | Missing GGUF runtime libraries. Downloading CUDA $major DLLs."
        Install-NyxTool $runtime
        $source = Split-Path (Get-NyxToolPath $runtime)
    } else {
        Write-Host "NYX | Reusing CUDA $major DLLs from $source"
    }
    # Keep DLLs next to this versioned server so Studio and its discovery subprocesses agree.
    foreach ($dll in $dlls) {
        $src = Join-Path $source $dll
        $dest = Join-Path $dir $dll
        if (!(Test-Path -LiteralPath $src -PathType Leaf)) { throw "Missing CUDA dependency: $src" }
        if (!(Test-Path -LiteralPath $dest)) {
            $temp = "$dest.$([guid]::NewGuid().ToString('N')).tmp"
            try {
                [IO.File]::Copy($src, $temp)
                [IO.File]::Move($temp, $dest)
            } finally {
                if (Test-Path -LiteralPath $temp) { [IO.File]::Delete($temp) }
            }
        }
    }
    if (!(Test-NyxLlamaCuda $server)) {
        throw "llama.cpp CUDA $major cannot see an NVIDIA GPU. Check the driver and CUDA DLLs. No CPU fallback."
    }
    return $server
}

function Get-NyxSessionBackend($Config, [string]$Requested = 'Default') {
    if ($Requested -in @('CUDA','Vulkan')) { return $Requested }
    if ($Requested -ne 'Default') { throw "Unknown GGUF backend: $Requested" }
    if ($Config.PSObject.Properties['llamaBackend']) {
        if ($Config.llamaBackend -notin @('CUDA','Vulkan')) { throw 'Invalid saved GGUF engine.' }
        return $Config.llamaBackend
    }
    # Older installations keep their original configured server.
    return 'Default'
}

function Initialize-NyxGguf($Config, [string]$Backend, [string]$Variant) {
    $selected = Get-NyxSessionBackend $Config $Backend
    $existing = if (!$Config.portableLlama) { Join-Path $Config.root 'runtime\llama.cpp\llama-server.exe' }
    if ($selected -eq 'CUDA') {
        Write-Host 'NYX | GGUF engine: NVIDIA CUDA. Checking llama.cpp independently of PyTorch.'
        try {
            return Get-NyxLlamaCuda $Variant $existing
        } catch {
            throw "GGUF CUDA setup failed. No automatic fallback. Retry Start-NYX.ps1 or choose -Backend Vulkan for one session. $($_.Exception.Message)"
        }
    }
    if ($selected -eq 'Default' -and $existing) {
        Write-Host "NYX | Keeping the configured local GGUF server: $existing"
        return $existing
    }
    Write-Host 'NYX | GGUF engine: Vulkan. Decision continues to use PyTorch CUDA.'
    Install-NyxTool 'llama'
    return Get-NyxToolPath 'llama'
}
