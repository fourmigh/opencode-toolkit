# opencode-toolkit one-click install/update script (Windows PowerShell)
#
# Usage (PowerShell):
#   irm https://raw.githubusercontent.com/fourmigh/opencode-toolkit/main/install.ps1 | iex
#   powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 --copy
#
# Environment variables:
#   OPENCODE_TOOLKIT_DIR   toolkit repository directory (default: %LOCALAPPDATA%\opencode-toolkit)
#   OPENCODE_TOOLKIT_REPO  toolkit repository URL (default: GitHub)

$RepoUrl = $env:OPENCODE_TOOLKIT_REPO
if ([string]::IsNullOrWhiteSpace($RepoUrl)) {
    $RepoUrl = 'https://github.com/fourmigh/opencode-toolkit.git'
}
$ToolkitDir = $env:OPENCODE_TOOLKIT_DIR
if ([string]::IsNullOrWhiteSpace($ToolkitDir)) {
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $ToolkitDir = Join-Path $env:LOCALAPPDATA 'opencode-toolkit'
    } else {
        $ToolkitDir = Join-Path $HOME '.opencode-toolkit'
    }
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host '[bootstrap] ERROR: git not found. Please install Git first.' -ForegroundColor Red
    exit 1
}

$Python = $null
$PythonPrefix = @()
$Candidates = @(
    @{ Exe = 'python'; Prefix = @() },
    @{ Exe = 'py'; Prefix = @('-3') },
    @{ Exe = 'python3'; Prefix = @() }
)
foreach ($Candidate in $Candidates) {
    $Exe = $Candidate.Exe
    if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) {
        continue
    }
    $CheckArgs = @()
    $CheckArgs += $Candidate.Prefix
    $CheckArgs += @('-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)')
    $Code = 1
    try {
        & $Exe @CheckArgs 2>$null | Out-Null
        $Code = $LASTEXITCODE
    } catch {
        $Code = 1
    }
    if ($Code -eq 0) {
        $Python = $Exe
        $PythonPrefix = $Candidate.Prefix
        break
    }
}
if ($null -eq $Python) {
    Write-Host '[bootstrap] ERROR: Python 3.9+ not found. Please install Python first.' -ForegroundColor Red
    exit 1
}

$GitDir = Join-Path $ToolkitDir '.git'
if (Test-Path -LiteralPath $GitDir) {
    Write-Host "[bootstrap] Updating $ToolkitDir"
    & git -C $ToolkitDir pull --ff-only
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[bootstrap] ERROR: git pull failed (local changes or network problem).' -ForegroundColor Red
        exit 1
    }
} elseif (Test-Path -LiteralPath $ToolkitDir) {
    Write-Host "[bootstrap] ERROR: $ToolkitDir exists but is not a Git repository. Set OPENCODE_TOOLKIT_DIR to another path." -ForegroundColor Red
    exit 1
} else {
    Write-Host "[bootstrap] Cloning $RepoUrl -> $ToolkitDir"
    $Parent = Split-Path -Parent $ToolkitDir
    if (-not [string]::IsNullOrWhiteSpace($Parent) -and -not (Test-Path -LiteralPath $Parent)) {
        New-Item -ItemType Directory -Path $Parent -Force | Out-Null
    }
    & git clone $RepoUrl $ToolkitDir
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[bootstrap] ERROR: git clone failed (check network/VPN or repository URL).' -ForegroundColor Red
        exit 1
    }
}

$InstallPy = Join-Path $ToolkitDir 'install.py'
if (-not (Test-Path -LiteralPath $InstallPy)) {
    Write-Host "[bootstrap] ERROR: install.py not found in $ToolkitDir" -ForegroundColor Red
    exit 1
}

$InstallArgs = @()
$InstallArgs += $PythonPrefix
$InstallArgs += $InstallPy
if ($null -ne $args -and $args.Count -gt 0) {
    $InstallArgs += $args
}
& $Python @InstallArgs
exit $LASTEXITCODE
