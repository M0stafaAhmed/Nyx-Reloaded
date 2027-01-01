@echo off
setlocal
set "NYX_SETUP_LOCATION=%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -Command ^
 "$ErrorActionPreference='Stop';" ^
 "try {" ^
 "  $dirs = @($env:NYX_SETUP_LOCATION,(Join-Path $env:USERPROFILE 'NYX/source/NYX-Windows'),'D:/NYX/source/NYX-Windows','C:/NYX/source/NYX-Windows');" ^
 "  $roots = @($dirs | Where-Object { (Test-Path -LiteralPath $_ -PathType Container) -and (Test-Path -LiteralPath (Join-Path $_ '.nyx/.nyx-installer') -PathType Leaf) } | ForEach-Object { (Get-Item -LiteralPath $_).FullName.TrimEnd([char]92) } | Sort-Object -Unique);" ^
 "  if ($roots.Count -ne 1) { throw 'Expected exactly one installed NYX checkout. No files changed.' }" ^
 "  Set-Location -LiteralPath $roots[0];" ^
 "  $cfg=Get-Content -Raw -Encoding UTF8 -LiteralPath '.nyx/install.json' | ConvertFrom-Json;" ^
 "  if (!(Test-Path -LiteralPath '.git' -PathType Container)) { throw 'NYX needs a Git installation.' }" ^
 "  if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $cfg.port) { throw 'Stop NYX and finish any training before enabling updates.' }" ^
 "  $tools=Get-Content -Raw -Encoding UTF8 -LiteralPath 'standalone/windows/tools.json' | ConvertFrom-Json; $git=Join-Path $roots[0] ('.nyx-tools/git-'+$tools.git.sha256.Substring(0,12)+'/cmd/git.exe');" ^
 "  function Invoke-NyxSetupGit { $output = & $git -c credential.helper= -c http.followRedirects=false @args; if ($LASTEXITCODE) { throw 'Git could not complete the operation. Check the output above.' }; return $output }" ^
 "  $url='https://github.com/M0stafaAhmed/Nyx-Reloaded.git';" ^
 "  if ((Invoke-NyxSetupGit remote get-url origin) -ne $url -or (Invoke-NyxSetupGit branch --show-current) -cne 'main') { throw 'Expected Nyx-Reloaded on main.' }" ^
 "  if (Invoke-NyxSetupGit status --porcelain --untracked-files=no) { throw 'Local changes detected. Nothing was overwritten.' }" ^
 "  if (Test-Path -LiteralPath 'standalone/update_start.py') { Write-Host 'NYX updates are already installed.' } else {" ^
 "    Write-Host 'NYX will update the installed checkout and build the interface.' $roots[0];" ^
 "    if ((Read-Host 'Enable NYX updates now? [Y/N]') -ne 'Y') { exit 0 }" ^
 "    Invoke-NyxSetupGit fetch --no-tags --no-recurse-submodules origin refs/heads/main:refs/remotes/origin/main;" ^
 "    Invoke-NyxSetupGit merge --ff-only --no-overwrite-ignore refs/remotes/origin/main;" ^
 "  }" ^
 "  & .\Start-NYX.ps1;" ^
 "} catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 (
    pause
    exit /b 1
)
