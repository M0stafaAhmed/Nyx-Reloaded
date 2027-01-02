# Fresh Windows bootstrap. Download this file outside the target checkout.
[CmdletBinding()]
param(
    [ValidatePattern('^(latest|[a-f0-9]{40})$')][string]$Revision = 'latest',
    [ValidatePattern('^(latest|nyx-v2-[a-f0-9]{24})$')][string]$Tag = 'latest',
    [int]$Port = 8899,
    [ValidateSet('Auto','Fresh','Migrate','GitHub','Manual')][string]$Mode = 'Auto',
    [string]$DataRoot, [string]$SourceRoot, [string]$SearchRoot, [switch]$Plan,
    [switch]$NoStart
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Open 64-bit Windows PowerShell on Windows x64.'
}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = if ($DataRoot) { $DataRoot } elseif (Test-Path -LiteralPath 'D:\') { 'D:\NYX' } else { Join-Path $env:USERPROFILE 'NYX' }
if ($root -notmatch '^[A-Za-z]:[\\/].+' -or [IO.Path]::GetFullPath($root) -eq [IO.Path]::GetPathRoot($root)) {
    throw 'Choose a dedicated local folder such as D:\NYX.'
}
$root = [IO.Path]::GetFullPath($root).TrimEnd([char]92)
if ($PSBoundParameters.ContainsKey('Tag')) {
    if ($Mode -notin @('Auto','GitHub')) { throw '-Tag is only for a GitHub restore.' }
    $Mode = 'GitHub'
}
if ($SourceRoot -and $SearchRoot) { throw 'Choose -SearchRoot or -SourceRoot.' }
if (($SourceRoot -or $SearchRoot -or $Plan) -and $Mode -notin @('Auto','Migrate')) {
    throw 'Local search and preview are for migration only.'
}
if ($SourceRoot) {
    $old = (Get-Item -LiteralPath $SourceRoot -Force).FullName.TrimEnd([char]92)
    if (($root + '\').StartsWith($old + '\', [StringComparison]::OrdinalIgnoreCase) -or
        ($old + '\').StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The old and new installation directories must be separate.'
    }
}
$parent = Join-Path $root 'source'
$target = Join-Path $parent 'NYX-Windows'
$url = 'https://github.com/M0stafaAhmed/Nyx-Reloaded.git'
$branch = 'main'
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
Write-Host "NYX | Prometheus destination: $root\models\Prometheus.gguf"
if (!(Test-Path -LiteralPath $target)) {
    $tmp = Join-Path $parent ('.nyx-setup-' + [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $tmp)
    try {
        # Only the bootstrap dependency is pinned. Git resolves the branch once per clone.
        $gitSha = 'e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28'
        $gitUrl = 'https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip'
        $NyxTools = Join-Path $tmp '.nyx-tools'
        $gitDir = Join-Path $NyxTools ("git-" + $gitSha.Substring(0,12))
        $zip = Join-Path $tmp 'git.zip'
        if ($SourceRoot) {
            $archive = Join-Path $SourceRoot ('source/NYX-Windows/.nyx-tools/downloads/' + [IO.Path]::GetFileName($gitUrl))
            if ((Test-Path -LiteralPath $archive -PathType Leaf) -and
                (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -eq $gitSha) {
                [IO.File]::Copy($archive, $zip, $false)
            }
        }
        if (!(Test-Path -LiteralPath $zip)) { Invoke-WebRequest -UseBasicParsing -Uri $gitUrl -OutFile $zip }
        if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $gitSha) {
            throw 'Unexpected portable Git checksum.'
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $gitDir)
        $downloads = Join-Path $NyxTools 'downloads'
        [void][IO.Directory]::CreateDirectory($downloads)
        [IO.File]::Move($zip, (Join-Path $downloads ([IO.Path]::GetFileName($gitUrl))))
        $git = Join-Path $gitDir 'cmd/git.exe'
        if (!(Test-Path -LiteralPath $git -PathType Leaf)) { throw 'Portable Git executable missing.' }
        [IO.File]::WriteAllText((Join-Path $gitDir '.nyx-sha256'), $gitSha)
        $code = Join-Path $tmp 'code'
        & $git -c core.longpaths=true clone --single-branch --no-tags --no-checkout --branch $branch $url $code
        if ($LASTEXITCODE -ne 0) { throw 'Download failed. Rerun the bootstrap.' }
        if ($Revision -eq 'latest') {
            $Revision = & $git -C $code rev-parse --verify "refs/remotes/origin/$branch"
            if ($LASTEXITCODE -ne 0 -or $Revision -notmatch '^[a-f0-9]{40}$') { throw 'Missing branch head.' }
        }
        & $git -C $code merge-base --is-ancestor $Revision HEAD
        if ($LASTEXITCODE -ne 0) { throw 'Revision not found on main.' }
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
        & $git -C $code config --local nyx.bootstrapRevision $Revision
        if ($LASTEXITCODE -ne 0) { throw 'Could not record the selected revision.' }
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
$origin = & $git -C $target remote get-url origin
if ($LASTEXITCODE -ne 0 -or $origin -ne $url) { throw 'Unexpected checkout origin. Folder preserved.' }
$current = & $git -C $target branch --show-current
if ($LASTEXITCODE -ne 0 -or $current -cne $branch) { throw 'Unexpected checkout branch. Folder preserved.' }
if ($Revision -eq 'latest') {
    $Revision = & $git -C $target config --local --get nyx.bootstrapRevision
    if ($LASTEXITCODE -ne 0 -or $Revision -notmatch '^[a-f0-9]{40}$') {
        throw 'Existing checkout preserved. Use Install-NYX.ps1 there or Start-NYX.ps1 after setup.'
    }
    Write-Host "NYX | Reusing original checkout. No in-place update."
}
$head = & $git -C $target rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $head -ne $Revision) { throw 'Existing source revision preserved.' }
Write-Host "NYX | $branch at $head"
$changes = & $git -C $target status --porcelain=v1 --untracked-files=no
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Check local edits before continuing.' }
$installer = Join-Path $target 'Install-NYX.ps1'
if (!(Test-Path -LiteralPath (Join-Path $target 'standalone/local_setup.py') -PathType Leaf)) {
    if ($Mode -ne 'GitHub') { throw 'This revision predates local migration. Use a fresh checkout of main.' }
    & $installer -FromGitHub -Tag $Tag -Port $Port -NoStart:$NoStart
} else {
    & $installer -Mode $Mode -DataRoot $root -SourceRoot $SourceRoot -SearchRoot $SearchRoot `
        -Plan:$Plan -Tag $Tag -Port $Port -NoStart:$NoStart
}
