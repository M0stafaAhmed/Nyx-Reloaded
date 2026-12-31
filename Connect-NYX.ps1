# One-time, in-place adoption of an extracted NYX Windows source tree.
# Run from the installation folder, with NYX and training stopped.
[CmdletBinding()]
param([string]$Folder = (Get-Location).Path)
$ErrorActionPreference = 'Stop'
$branch = 'consolidation/standalone'
$url = 'https://github.com/M0stafaAhmed/Nyx-Reloaded.git'
$before = '74be2295d8c20001e3b5f1a4c3c8a0446cd8661c'
$fixed = 'ca3e2c6922c2dcbb0e2c73370835a9831ef0c867'
$connected = '44f3abd90ebcde08c23076cc19c73925b4f13351'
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
Get-Command git -CommandType Application -ErrorAction Stop | Out-Null
Push-Location -LiteralPath $root
try {
    foreach ($path in '.', 'standalone', 'Sync-NYX.ps1', 'standalone/github_sync.py', 'Install-NYX.ps1') {
        Assert-NyxPath $path
    }
    $dest = Join-Path $root '.git'
    if (Test-Path -LiteralPath $dest) {
        # Existing checkouts and worktrees keep their metadata and index.
        if ((Invoke-NyxGit branch --show-current) -cne $branch -or
            (Invoke-NyxGit remote get-url origin) -notin @($url, $url.Substring(0,$url.Length-4), 'git@github.com:M0stafaAhmed/Nyx-Reloaded.git')) {
            throw 'Different origin or branch. Existing repository preserved.'
        }
        if (Invoke-NyxGit status --porcelain=v1 --untracked-files=no) {
            throw 'Local tracked edits found. Existing checkout preserved.'
        }
        Invoke-NyxGit pull --ff-only origin $branch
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
                    foreach ($version in $before, $fixed, $connected) {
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
    Write-Host "NYX | Connected at $(Invoke-NyxGit rev-parse --short HEAD). Future updates: git pull"
} finally {
    Pop-Location
}
