# Windows launcher for the azd hooks: `azd up` from PowerShell or cmd lands here (azure.yaml, `windows:` variants).
# The hooks are bash scripts. From PowerShell, `sh` is usually not on PATH, and a bare `bash` is usually WSL's
# launcher (C:\Windows\System32\bash.exe), which can't open C:\ paths. So find Git Bash explicitly and run the same
# script with it: one implementation for every OS.
#   run-hook.ps1 <script path relative to the repo root>      e.g. infra/hooks/core-preprovision.sh
# Works in PowerShell 7 (azd's `pwsh`) and Windows PowerShell 5.1.
param([Parameter(Mandatory = $true)][string]$Script)

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$target = Join-Path $repo $Script
if (-not (Test-Path $target)) {
    Write-Host "ERROR: hook script not found: $target" -ForegroundColor Red
    exit 1
}

$candidates = @($env:GIT_BASH)                                     # optional override: full path to bash.exe
$git = Get-Command git -ErrorAction SilentlyContinue
if ($git) {
    $gitRoot = Split-Path (Split-Path $git.Source)                 # ...\Git\cmd\git.exe -> ...\Git
    $candidates += (Join-Path $gitRoot 'bin\bash.exe'), (Join-Path (Split-Path $gitRoot) 'bin\bash.exe')
}
$candidates += "$env:ProgramFiles\Git\bin\bash.exe", "$env:LOCALAPPDATA\Programs\Git\bin\bash.exe"
$bash = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $bash) {
    Write-Host "ERROR: Git Bash not found. The azd hooks are bash scripts; on Windows they need Git for Windows" -ForegroundColor Red
    Write-Host "       (winget install --id Git.Git -e), or set GIT_BASH to bash.exe, or use WSL or Codespaces." -ForegroundColor Red
    exit 1
}

& $bash ($target -replace '\\', '/')
exit $LASTEXITCODE
