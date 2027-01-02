# Fresh Windows bootstrap. Download this file outside the target checkout.
[CmdletBinding()]
param(
    [ValidatePattern('^(latest|[a-f0-9]{40})$')][string]$Revision = 'latest',
    [ValidatePattern('^(latest|nyx-v2-[a-f0-9]{24})$')][string]$Tag = 'latest',
    [int]$Port,
    [ValidateSet('main','development')][string]$Channel,
    [ValidateSet('Auto','Fresh','Migrate','GitHub','Manual')][string]$Mode = 'Auto',
    [string]$DataRoot, [string]$SourceRoot, [string]$SearchRoot, [switch]$Plan,
    [switch]$NoStart,
    [ValidateSet('CUDA','Vulkan')][string]$Backend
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
# A downloaded script has no Git metadata. The documented development command
# passes -Channel. Resume always stays on the existing checkout's branch.
$branch = if ($Channel) { $Channel.ToLowerInvariant() } else { 'main' }
# Trust pin for the bootstrap tool only. NYX itself always resolves the requested branch or revision.
$gitSha = 'e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28'
foreach ($key in 'GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE','GIT_COMMON_DIR','GIT_OBJECT_DIRECTORY') {
    if (Test-Path "Env:$key") { throw "Open a clean PowerShell session without $key." }
}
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
Write-Host "NYX | Destination: $root"
Write-Host "NYX | Put local .gguf models directly in $root\models. Choose a model in NYX."
Write-Host "NYX | Preparing the installer. You can copy an old installation or start fresh."
$newCheckout = !(Test-Path -LiteralPath $target)
if (!$Channel) {
    $source = if ($newCheckout) { $PSScriptRoot } else { $target }
    $headFile = Join-Path $source '.git/HEAD'
    if (Test-Path -LiteralPath $headFile -PathType Leaf) {
        $reference = [IO.File]::ReadAllText($headFile).Trim()
        if ($reference -cmatch '^ref: refs/heads/(main|development)$') { $branch = $Matches[1] }
        else { throw 'Unsupported checkout branch. Choose a supported channel.' }
    }
}
if ($newCheckout) {
    $tmp = Join-Path $parent ('.nyx-setup-' + [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $tmp)
    try {
        # Only the bootstrap dependency is pinned. Git resolves the branch once per clone.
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
        if (!(Test-Path -LiteralPath $zip)) {
            Write-Host 'NYX | Downloading portable Git for this checkout.'
            Invoke-WebRequest -UseBasicParsing -Uri $gitUrl -OutFile $zip
        }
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
        Write-Host "NYX | Getting NYX from $branch. First setup may take a few minutes."
        & $git -c core.longpaths=true clone --single-branch --no-tags --no-checkout --branch $branch $url $code
        if ($LASTEXITCODE -ne 0) { throw 'Download failed. Rerun the bootstrap.' }
        if ($Revision -eq 'latest') {
            $Revision = & $git -C $code rev-parse --verify "refs/remotes/origin/$branch"
            if ($LASTEXITCODE -ne 0 -or $Revision -notmatch '^[a-f0-9]{40}$') { throw 'Missing branch head.' }
        }
        & $git -C $code merge-base --is-ancestor $Revision HEAD
        if ($LASTEXITCODE -ne 0) { throw "Revision not found on $branch." }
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
# Find the installed Git from this checkout's tool pin, even after a bootstrap upgrade.
$tools = Join-Path $target '.nyx-tools'
$build = Join-Path $target '.nyx'
$cfgPath = Join-Path $build 'install.json'
$lock = Join-Path $tools 'setup.lock'
foreach ($path in $tools,$build,$lock,$cfgPath,(Join-Path $target '.git')) {
    if ((Test-Path -LiteralPath $path) -and
        ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Linked path preserved: $path"
    }
}
$manifest = Join-Path $target 'standalone/windows/tools.json'
if (!(Test-Path -LiteralPath $manifest -PathType Leaf) -or
    !(Test-Path -LiteralPath (Join-Path $target '.git') -PathType Container)) {
    throw "Existing folder preserved. Expected a NYX Windows Git installation in $target."
}
$pin = (Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json).git
if ($pin.sha256 -notmatch '^[a-f0-9]{64}$' -or $pin.exe -ne 'cmd/git.exe') { throw 'Invalid Git tool pin.' }
$git = $null
foreach ($digest in $gitSha,$pin.sha256) {
    $gitDir = Join-Path $tools ('git-' + $digest.Substring(0,12))
    if (!(Test-Path -LiteralPath $gitDir)) { continue }
    $candidate = Join-Path $gitDir $pin.exe
    if (((Get-Item -LiteralPath $gitDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        !(Test-Path -LiteralPath $candidate -PathType Leaf) -or
        (Get-Content -LiteralPath (Join-Path $gitDir '.nyx-sha256') -Raw).Trim() -ne $digest) {
        throw 'Unrecognized Git tool folder. Existing files preserved.'
    }
    $git = $candidate
    break
}
if (!$git) { throw 'Expected the portable Git installed by NYX. Folder preserved.' }
$extra = @{}
if ($Backend) { $extra.Backend = $Backend }
if ($PSBoundParameters.ContainsKey('Port')) { $extra.Port = $Port }

function Sync-NyxCheckout {
    param([switch]$Update)
    $origin = & $git -C $target remote get-url origin
    if ($LASTEXITCODE -ne 0 -or $origin -ne $url) { throw 'Unexpected checkout origin. Folder preserved.' }
    $current = & $git -C $target branch --show-current
    if ($LASTEXITCODE -ne 0 -or $current -cne $branch) { throw 'Unexpected checkout branch. Folder preserved.' }
    $head = & $git -C $target rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $head -notmatch '^[a-f0-9]{40}$') { throw 'Cannot read checkout revision.' }
    $changes = & $git -C $target status --porcelain=v1 --untracked-files=no
    if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Check local edits before continuing.' }
    if ($Revision -ne 'latest' -and $head -ne $Revision) { throw 'Existing source revision preserved.' }
    if (!$Update) { return $head }
    if (Test-Path -LiteralPath $cfgPath) { throw 'Setup completed elsewhere. Rerun the same command.' }
    if ((Test-Path -LiteralPath $build) -and
        !(Test-Path -LiteralPath (Join-Path $build '.nyx-installer') -PathType Leaf)) {
        throw 'Unrecognized build preserved. Expected a NYX installer build.'
    }
    foreach ($state in 'MERGE_HEAD','CHERRY_PICK_HEAD','REVERT_HEAD','rebase-merge','rebase-apply','BISECT_START','index.lock','info/sparse-checkout') {
        if (Test-Path -LiteralPath (Join-Path $target ".git/$state")) {
            throw 'Finish the active Git operation or use a complete checkout.'
        }
    }
    $initial = & $git -C $target config --local --get nyx.bootstrapRevision
    if ($LASTEXITCODE -ne 0 -or $initial -notmatch '^[a-f0-9]{40}$') { throw 'Unrecognized checkout preserved.' }
    & $git -C $target merge-base --is-ancestor $initial $head
    if ($LASTEXITCODE -ne 0) { throw 'Unexpected local history. Checkout preserved.' }
    Write-Host "NYX | Checking $branch before resuming setup from $head."
    & $git -C $target fetch --no-tags origin "refs/heads/$branch" | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Cannot check $branch. Rerun the same command when connected." }
    $next = & $git -C $target rev-parse --verify FETCH_HEAD
    if ($LASTEXITCODE -ne 0 -or $next -notmatch '^[a-f0-9]{40}$') { throw "Missing $branch revision." }
    if ($head -eq $next) { return $head }
    & $git -C $target merge-base --is-ancestor $head $next
    if ($LASTEXITCODE -ne 0) { throw "Local history differs from $branch. Checkout preserved." }
    $paths = & $git -C $target diff --name-only --no-renames $head $next
    if ($LASTEXITCODE -ne 0 -or ($paths -match '^(\.nyx(-tools)?|studio/frontend/(dist|node_modules))/')) {
        throw 'Cannot update over local runtime files.'
    }
    # A change to build inputs invalidates the old wheel even if setup stops just after the merge.
    if ((Test-Path -LiteralPath $build) -and
        ($paths -match '^(studio/|native_r4/|r2/|unsloth/|pyproject\.toml$|uv\.lock$|standalone/(setup_cuda\.py|windows-.*-observed\.txt)$)')) {
        [void][IO.Directory]::CreateDirectory((Join-Path $build '.rebuild-required'))
    }
    & $git -C $target -c core.longpaths=true merge --ff-only --no-overwrite-ignore $next | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Setup update stopped. Review the Git error.' }
    $head = & $git -C $target rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $head -ne $next) { throw 'Unexpected setup revision.' }
    $changes = & $git -C $target status --porcelain=v1 --untracked-files=no
    if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Setup files changed during update. Review local edits.' }
    return $head
}

$update = !$newCheckout -and $Revision -eq 'latest' -and !$Plan -and !(Test-Path -LiteralPath $cfgPath)
$guard = $null
try {
    if ($update) {
        try {
            $guard = [IO.File]::Open($lock, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        } catch [IO.IOException] {
            throw 'Cannot acquire the setup lock. Finish any active setup and rerun the same command.'
        }
    }
    $head = Sync-NyxCheckout -Update:$update
} finally {
    # The Python installer acquires the very same lock for its data and build phases.
    if ($guard) { $guard.Dispose() }
}
if (!$newCheckout -and (Test-Path -LiteralPath $cfgPath -PathType Leaf)) {
    $saved = Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($saved.root -ne $root -or $Mode -ne 'Auto' -or $Plan -or $SourceRoot -or $SearchRoot) {
        throw "Existing installation preserved. Use a separate destination to copy data. Current installation: $target"
    }
    Write-Host "NYX | Already installed. Keeping your files and settings. Use Settings > About for updates."
    if (!$NoStart) {
        & (Join-Path $target 'Start-NYX.ps1') @extra
    }
    return
}
if ($update) { Write-Host "NYX | Resuming setup with the latest $branch." }
Write-Host "NYX | $branch at $head"
$installer = Join-Path $target 'Install-NYX.ps1'
if (!(Test-Path -LiteralPath (Join-Path $target 'standalone/local_setup.py') -PathType Leaf)) {
    if ($Mode -ne 'GitHub') { throw 'This revision predates local migration. Use a fresh checkout of this channel.' }
    & $installer -FromGitHub -Tag $Tag -NoStart:$NoStart @extra
} else {
    & $installer -Mode $Mode -DataRoot $root -SourceRoot $SourceRoot -SearchRoot $SearchRoot `
        -Plan:$Plan -Tag $Tag -NoStart:$NoStart @extra
}
