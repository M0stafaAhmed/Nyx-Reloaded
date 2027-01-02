# One-time, in-place adoption of an extracted NYX Windows source tree.
# Run from the installation folder, with NYX and training stopped.
[CmdletBinding()]
param([string]$Folder = (Get-Location).Path, [ValidateSet('main','development')][string]$Channel)
$ErrorActionPreference = 'Stop'
$branch = if ($Channel) { $Channel.ToLowerInvariant() } else { 'main' }
$legacy = 'consolidation/standalone'
$url = 'https://github.com/M0stafaAhmed/Nyx-Reloaded.git'
$before = '74be2295d8c20001e3b5f1a4c3c8a0446cd8661c'
$fixed = 'ca3e2c6922c2dcbb0e2c73370835a9831ef0c867'
$connected = '44f3abd90ebcde08c23076cc19c73925b4f13351'
$recent = '63f74b8d4626b04040831f6ba11dc1431a5c945c'
$prior = '1acc0ea2ac91fd8526b25713241e4f7ff7ea2c08'
$root = (Get-Item -LiteralPath $Folder -Force).FullName
function Invoke-NyxGit {
    & git @args
    if ($LASTEXITCODE -ne 0) { throw "Git failed ($LASTEXITCODE) during $($args[0])." }
}
function Assert-NyxPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Linked path preserved. Check $Path"
    }
}
foreach ($key in 'GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE','GIT_COMMON_DIR','GIT_OBJECT_DIRECTORY') {
    if (Test-Path "Env:$key") { throw "Open a fresh PowerShell session without $key." }
}
if (!(Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {
    $portable = Join-Path $root '.nyx-tools/git-e9a9cad9be79/cmd/git.exe'
    if (!(Test-Path -LiteralPath $portable -PathType Leaf)) { throw 'Git not found.' }
    $env:PATH = (Split-Path $portable) + ';' + $env:PATH
}
Push-Location -LiteralPath $root
try {
    foreach ($path in '.', 'standalone', 'Sync-NYX.ps1', 'standalone/github_sync.py', 'Install-NYX.ps1') {
        Assert-NyxPath $path
    }
    $dest = Join-Path $root '.git'
    if (Test-Path -LiteralPath $dest) {
        # Existing checkouts and worktrees keep their metadata and index.
        $current = Invoke-NyxGit branch --show-current
        if (!$Channel -and $current -ceq 'development') { $branch = $current }
        if ($current -cnotin @($branch, $legacy) -or
            (Invoke-NyxGit remote get-url origin) -notin @($url, $url.Substring(0,$url.Length-4), 'git@github.com:M0stafaAhmed/Nyx-Reloaded.git')) {
            throw 'Different origin or branch. Existing repository preserved.'
        }
        if (Invoke-NyxGit status --porcelain=v1 --untracked-files=no) {
            throw 'Local tracked edits found. Existing checkout preserved.'
        }
        $spec = "refs/heads/${branch}:refs/remotes/origin/$branch"
        $tracking = "origin/$branch"
        $specs = @(Invoke-NyxGit config --get-all remote.origin.fetch)
        if (!$specs.Where({ $_.TrimStart('+') -cin @($spec, 'refs/heads/*:refs/remotes/origin/*') })) {
            Invoke-NyxGit remote set-branches --add origin $branch
        }
        Invoke-NyxGit fetch --no-tags origin $spec
        Invoke-NyxGit merge-base --is-ancestor HEAD $tracking
        if ($current -ceq $legacy) {
            if (Invoke-NyxGit branch --list $branch) {
                Invoke-NyxGit merge-base --is-ancestor $branch $tracking
                Invoke-NyxGit checkout --no-overwrite-ignore $branch
            } else {
                Invoke-NyxGit checkout --no-overwrite-ignore -b $branch $tracking
            }
        }
        Invoke-NyxGit merge --ff-only --no-overwrite-ignore $tracking
        Invoke-NyxGit branch "--set-upstream-to=origin/$branch" $branch
    } else {
        $parent = (Get-Item -LiteralPath $root).Parent
        while ($parent) {
            if (Test-Path -LiteralPath (Join-Path $parent.FullName '.git')) {
                throw 'This folder is inside another Git checkout. No changes made.'
            }
            $parent = $parent.Parent
        }
        # Stage metadata only, on the same volume. Never add workstation files.
        $tmp = Join-Path $root ('.nyx-connect-' + [guid]::NewGuid().ToString('N'))
        [void](New-Item -Path $tmp -ItemType Directory)
        try {
            Invoke-NyxGit clone --filter=blob:none --single-branch --no-tags --no-checkout --branch $branch $url $tmp
            $meta = Join-Path $tmp '.git'
            $repo = @("--git-dir=$meta", "--work-tree=$root")
            Invoke-NyxGit @repo config core.filemode false
            Invoke-NyxGit @repo config core.autocrlf false
            Invoke-NyxGit @repo read-tree HEAD
            $dirty = @(Invoke-NyxGit @repo status --porcelain=v1 --untracked-files=no)
            $paths = @()
            if ($dirty.Count) {
                $known = @(Invoke-NyxGit @repo diff --name-only --diff-filter=AM $before HEAD)
                foreach ($entry in $dirty) {
                    $name = $entry.Substring(3)
                    if ($name -cnotin $known) {
                        throw "Unexpected local difference preserved: $entry"
                    }
                    if ($entry -ceq " D $name" -and !(Test-Path -LiteralPath $name) -and
                        !(Invoke-NyxGit @repo ls-tree $before -- $name)) {
                        $paths += $name
                        continue
                    }
                    Assert-NyxPath $name
                    $hash = Invoke-NyxGit @repo hash-object --no-filters -- $name
                    $matchesSource = $false
                    foreach ($version in $before, $fixed, $connected, $recent, $prior) {
                        $old = Invoke-NyxGit @repo ls-tree $version -- $name
                        if ($old -and $hash -eq ($old -split '\s+')[2]) {
                            $matchesSource = $true
                            break
                        }
                    }
                    if ($entry -cne " M $name" -or !$matchesSource) {
                        throw "Local edit preserved: $name"
                    }
                    $paths += $name
                }
                # Restore additions and files matching a known NYX release byte for byte.
                Invoke-NyxGit @repo restore --worktree -- @paths
                if (Invoke-NyxGit @repo status --porcelain=v1 --untracked-files=no) {
                    throw 'Source verification failed. Git metadata was not installed.'
                }
            }
            [IO.Directory]::Move($meta, $dest)
        } finally {
            if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
        }
    }
    Invoke-NyxGit config --local pull.ff only
    if ((Invoke-NyxGit rev-parse --abbrev-ref '@{upstream}') -ne "origin/$branch" -or
        (Invoke-NyxGit rev-parse HEAD) -ne (Invoke-NyxGit rev-parse '@{upstream}')) {
        throw 'Check tracking or local commits before syncing data.'
    }
    Invoke-NyxGit status -sb --untracked-files=no
    Write-Host "NYX | Connected at $(Invoke-NyxGit rev-parse --short HEAD). In NYX, use Settings > About > Check for updates."
} finally {
    Pop-Location
}
