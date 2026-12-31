# Fresh Windows bootstrap. Download this file outside the target checkout.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{40}$')][string]$Revision,
    [Parameter(Mandatory)][ValidatePattern('^nyx-v2-[a-f0-9]{24}$')][string]$Tag,
    [int]$Port = 8899,
    [switch]$NoStart
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Open 64-bit Windows PowerShell on Windows x64.'
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = if (Test-Path -LiteralPath 'D:\') { 'D:\NYX' } else { Join-Path $env:USERPROFILE 'NYX' }
$parent = Join-Path $root 'source'
$target = Join-Path $parent 'NYX-Windows'
$url = 'https://github.com/M0stafaAhmed/Nyx-Reloaded.git'
$branch = 'consolidation/standalone'
foreach ($directory in $root,(Join-Path $root 'models'),$parent,$target) {
    if (Test-Path -LiteralPath $directory) {
        $item = Get-Item -Force -LiteralPath $directory
        if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Use a direct folder: $directory"
        }
    }
}
[void][IO.Directory]::CreateDirectory((Join-Path $root 'models'))
[void][IO.Directory]::CreateDirectory($parent)
Write-Host "NYX | Manual GGUF location: $root\models\Prometheus.gguf"
if (!(Test-Path -LiteralPath $target)) {
    $tmp = Join-Path $parent ('.nyx-setup-' + [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $tmp)
    try {
        $scripts = Join-Path $tmp 'standalone/windows'
        [void][IO.Directory]::CreateDirectory($scripts)
        $pins = @{
            'tools.ps1' = 'f882924a7b7741d3ce4fa4960c6db9b3b901ed282f693a42808c67d1231d9510'
            'tools.json' = '8d87d23540fe0ec223b03fc6781f664d8992f7257daff49c591f0bfccb0d33ee'
        }
        foreach ($name in $pins.Keys) {
            $file = Join-Path $scripts $name
            Invoke-WebRequest -UseBasicParsing -Uri "https://raw.githubusercontent.com/M0stafaAhmed/Nyx-Reloaded/$Revision/standalone/windows/$name" -OutFile $file
            if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $pins[$name]) {
                throw "Unexpected bootstrap file: $name"
            }
        }
        if ($PSVersionTable.Platform -ne 'Unix') {
            Unblock-File -LiteralPath (Join-Path $scripts 'tools.ps1')
        }
        . (Join-Path $scripts 'tools.ps1')
        Install-NyxTool 'git'
        $git = Get-NyxToolPath 'git'
        $code = Join-Path $tmp 'code'
        & $git -c core.longpaths=true clone --single-branch --no-tags --no-checkout --branch $branch $url $code
        if ($LASTEXITCODE -ne 0) { throw 'Download failed. Rerun the bootstrap.' }
        & $git -C $code merge-base --is-ancestor $Revision HEAD
        if ($LASTEXITCODE -ne 0) { throw 'Revision not found on the NYX standalone branch.' }
        & $git -C $code config --local core.autocrlf false
        if ($LASTEXITCODE -ne 0) { throw 'Could not configure Git text handling.' }
        & $git -C $code -c core.longpaths=true switch -c nyx-install $Revision
        if ($LASTEXITCODE -ne 0) { throw 'Could not check out the pinned NYX revision.' }
        & $git -C $code branch -M $branch
        if ($LASTEXITCODE -ne 0) { throw 'Local branch setup failed.' }
        & $git -C $code branch "--set-upstream-to=origin/$branch"
        if ($LASTEXITCODE -ne 0) { throw 'Tracking setup failed.' }
        & $git -C $code config --local pull.ff only
        if ($LASTEXITCODE -ne 0) { throw 'Could not configure fast-forward updates.' }
        [IO.Directory]::Move($NyxTools, (Join-Path $code '.nyx-tools'))
        [IO.Directory]::Move($code, $target)
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    }
}
# A rerun must not switch, reset or overwrite an existing checkout.
$git = Join-Path $target '.nyx-tools/git-e9a9cad9be79/cmd/git.exe'
if (!(Test-Path -LiteralPath $git -PathType Leaf) -or !(Test-Path -LiteralPath (Join-Path $target '.git') -PathType Container)) {
    throw "Existing folder preserved. Expected a NYX Windows Git installation in $target."
}
$head = & $git -C $target rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $head -ne $Revision) { throw 'Existing source revision preserved.' }
$changes = & $git -C $target status --porcelain=v1 --untracked-files=no
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Check local edits before continuing.' }
& (Join-Path $target 'Install-NYX.ps1') -FromGitHub -Tag $Tag -Port $Port -NoStart:$NoStart
