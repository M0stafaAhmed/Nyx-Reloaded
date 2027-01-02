# Use a disposable origin with two installer revisions and the real bootstrap Git.
param([Parameter(Mandatory)][string]$GitDirectory, [ValidateSet('main','development')][string]$Channel = 'main')
$ErrorActionPreference = 'Stop'
$checkout = Split-Path (Split-Path $PSScriptRoot)
$temp = Join-Path ([IO.Path]::GetTempPath()) ('nyx-retry-' + [guid]::NewGuid().ToString('N'))
$remote = Join-Path $temp 'origin'
$root = Join-Path $temp 'another path [2]'
$target = Join-Path $root 'source/NYX-Windows'
$entry = Join-Path $temp 'Restore-NYX.ps1'
$pin = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'tools.json') -Raw | ConvertFrom-Json).git
$git = Join-Path $GitDirectory $pin.exe
function Invoke-FixtureGit {
    & $git -c user.name=Test -c user.email=test@example.invalid -c commit.gpgSign=false -c core.autocrlf=false @args
    if ($LASTEXITCODE -ne 0) { throw "Fixture Git failed during $args" }
}
function Assert-Stopped([string]$Reason) {
    try { & $entry -DataRoot $root } catch {
        if ($_.Exception.Message -match $Reason) { return }
        throw
    }
    throw "Expected setup to stop for $Reason."
}
try {
    [void][IO.Directory]::CreateDirectory((Join-Path $remote 'standalone/windows'))
    $url = [uri]::new($remote, [UriKind]::Absolute).AbsoluteUri
    $script = [IO.File]::ReadAllText((Join-Path $checkout 'Restore-NYX.ps1'))
    # Change only the trusted origin in the isolated test copy, never the user's settings.
    $script = $script -replace '(?m)^\$url = ''[^'']+''', ("`$url = '" + $url + "'")
    [IO.File]::WriteAllText($entry, $script)
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'tools.json') -Destination (Join-Path $remote 'standalone/windows')
    [IO.File]::WriteAllText((Join-Path $remote 'standalone/local_setup.py'), '# fixture')
    $install = Join-Path $remote 'Install-NYX.ps1'
    [IO.File]::WriteAllText($install, "throw 'old installer'")
    Invoke-FixtureGit init -q -b $Channel $remote
    Invoke-FixtureGit -C $remote add .
    Invoke-FixtureGit -C $remote commit -qm before
    $old = Invoke-FixtureGit -C $remote rev-parse HEAD
    [void][IO.Directory]::CreateDirectory((Split-Path $target))
    Invoke-FixtureGit clone -q --single-branch --no-tags $url $target
    Invoke-FixtureGit -C $target config --local nyx.bootstrapRevision $old
    Invoke-FixtureGit -C $target config --local core.autocrlf false
    $tools = Join-Path $target '.nyx-tools'
    [void][IO.Directory]::CreateDirectory($tools)
    Copy-Item -LiteralPath $GitDirectory -Destination $tools -Recurse
    $build = Join-Path $target '.nyx'
    [void][IO.Directory]::CreateDirectory($build)
    [void][IO.Directory]::CreateDirectory((Join-Path $root 'models'))
    $keep = @((Join-Path $root '.nyx-local-copy.json'), (Join-Path $root 'models/previous.gguf'),
              (Join-Path $build '.nyx-installer'), (Join-Path $build '.wheel-ready'))
    foreach ($path in $keep) { [IO.File]::WriteAllText($path, 'preserve') }
    $updated = @'
param($DataRoot, $Mode, $Port, $SourceRoot, $SearchRoot, $Tag, [switch]$Plan, [switch]$NoStart)
if ($Mode -ne 'Auto' -or $PSBoundParameters.ContainsKey('Port')) { throw 'Lost saved preferences.' }
$lock = Join-Path $PSScriptRoot '.nyx-tools/setup.lock'
$probe = [IO.File]::Open($lock, 'Open', 'ReadWrite', 'None')
$probe.Dispose()
[IO.File]::AppendAllText((Join-Path $DataRoot 'calls'), 'new')
'@
    [IO.File]::WriteAllText($install, $updated)
    Invoke-FixtureGit -C $remote commit -qam after
    $new = Invoke-FixtureGit -C $remote rev-parse HEAD
    foreach ($options in @(@{Plan=$true}, @{Revision=$old})) {
        try { & $entry -DataRoot $root @options } catch {
            if ($_.Exception.Message -ne 'old installer') { throw }
            continue
        }
        throw 'Preview or explicit revision changed the checkout.'
    }
    $guard = [IO.File]::Open((Join-Path $tools 'setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try { Assert-Stopped 'setup lock' } finally { $guard.Dispose() }
    $local = Join-Path $target 'Install-NYX.ps1'
    [IO.File]::WriteAllText($local, 'local edit')
    Assert-Stopped 'local edits'
    if ((Invoke-FixtureGit -C $target rev-parse HEAD) -ne $old -or [IO.File]::ReadAllText($local) -ne 'local edit') {
        throw 'Local changes were lost.'
    }
    Invoke-FixtureGit -C $target restore -- Install-NYX.ps1
    & $entry -DataRoot $root
    & $entry -DataRoot $root
    if ((Invoke-FixtureGit -C $target rev-parse HEAD) -ne $new -or
        [IO.File]::ReadAllText((Join-Path $root 'calls')) -ne 'newnew' -or
        (Test-Path -LiteralPath (Join-Path $build '.rebuild-required'))) { throw 'Incorrect setup revision or build reuse.' }
    foreach ($path in $keep) {
        if ([IO.File]::ReadAllText($path) -ne 'preserve') { throw "Lost state at $path" }
    }
    [void][IO.Directory]::CreateDirectory((Join-Path $remote 'studio/frontend'))
    [IO.File]::WriteAllText((Join-Path $remote 'studio/frontend/app.js'), '// changed')
    Invoke-FixtureGit -C $remote add .
    Invoke-FixtureGit -C $remote commit -qm interface
    $config = Join-Path $build 'install.json'
    [IO.File]::WriteAllText($config, (@{root=$root} | ConvertTo-Json))
    & $entry -DataRoot $root -NoStart
    if ((Invoke-FixtureGit -C $target rev-parse HEAD) -ne $new) { throw 'Reinstalled a completed installation.' }
    Remove-Item -LiteralPath $config
    & $entry -DataRoot $root
    if (!(Test-Path -LiteralPath (Join-Path $build '.rebuild-required'))) { throw 'Reused a stale interface.' }
    Invoke-FixtureGit -C $target commit --allow-empty -qm divergent
    $divergent = Invoke-FixtureGit -C $target rev-parse HEAD
    Assert-Stopped 'history differs'
    # Verify the protected commit after the expected nonzero merge-base check.
    if ((Invoke-FixtureGit -C $target rev-parse HEAD) -ne $divergent) { throw 'Changed divergent history.' }
    Write-Host 'PASS interrupted setup, fast-forward, lock handoff, repeat, build refresh and protected states.'
} finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }
}
