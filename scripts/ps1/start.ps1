<#
.SYNOPSIS
  Start the attendance service in background (pythonw).
.NOTES
  Located under  <project_root>/scripts/ps1/
  Pure-ASCII output to avoid PowerShell 5.1 GBK decoding issues.
#>
param(
    [string]$LogDir,
    [string]$PidFile,
    [string]$ConfigFile
)

$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $RootDir

if (-not $LogDir)     { $LogDir     = Join-Path $RootDir "logs" }
if (-not $PidFile)    { $PidFile    = Join-Path $RootDir "app.pid" }
if (-not $ConfigFile) { $ConfigFile = Join-Path $RootDir "config.yaml" }

$MainPy = Join-Path $RootDir "main.py"

function Test-Running {
    param([string]$Pf)
    if (-not (Test-Path $Pf)) { return $null }
    $pidStr = (Get-Content -LiteralPath $Pf -Raw -ErrorAction SilentlyContinue).Trim()
    if (-not $pidStr) { return $null }
    [int]$pidNum = 0
    if (-not [int]::TryParse($pidStr, [ref]$pidNum)) { return $null }
    $proc = Get-Process -Id $pidNum -ErrorAction SilentlyContinue
    if ($null -ne $proc -and $proc.ProcessName -match 'python') { return $pidNum }
    return $null
}

$running = Test-Running -Pf $PidFile
if ($null -ne $running) {
    Write-Host "[INFO] Service already running (PID=$running). Use restart.ps1 to restart." -ForegroundColor Yellow
    exit 0
}

if (Test-Path $PidFile) {
    Write-Host "[WARN] Stale PID file found, removing." -ForegroundColor Yellow
    Remove-Item -LiteralPath $PidFile -Force
}

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$pythonw = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($null -ne $pythonw) {
    $exe = $pythonw.Source
} else {
    $py = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -eq $py) {
        Write-Host "[ERR]  python not found in PATH." -ForegroundColor Red
        exit 1
    }
    $exe = $py.Source
    Write-Host "[WARN] pythonw not found, using python.exe (closing terminal stops service)." -ForegroundColor Yellow
}

$stdoutLog = Join-Path $LogDir "stdout.log"
$argList = @(
    "`"$MainPy`"",
    "--config",   "`"$ConfigFile`"",
    "--log-dir",  "`"$LogDir`"",
    "--pid-file", "`"$PidFile`""
)

Write-Host "[INFO] Root      : $RootDir"
Write-Host "[INFO] LogDir    : $LogDir"
Write-Host "[INFO] PidFile   : $PidFile"
Write-Host "[INFO] Starting attendance service in background ..."

$proc = Start-Process -FilePath $exe `
    -ArgumentList $argList `
    -WorkingDirectory $RootDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $stdoutLog `
    -RedirectStandardError  "$stdoutLog.err" `
    -PassThru

Start-Sleep -Milliseconds 300
if (-not (Test-Path $PidFile)) {
    Set-Content -LiteralPath $PidFile -Value $proc.Id -Encoding ASCII
}

for ($i = 0; $i -lt 20; $i++) {
    if (Test-Path $PidFile) {
        $pid2 = (Get-Content $PidFile -Raw).Trim()
        if ($pid2) {
            $alive = Get-Process -Id ([int]$pid2) -ErrorAction SilentlyContinue
            if ($null -ne $alive) {
                Write-Host "[OK]   Started PID=$pid2" -ForegroundColor Green
                Write-Host "       Use status.ps1 / stop.ps1"
                exit 0
            }
        }
    }
    Start-Sleep -Milliseconds 500
}

Write-Host "[ERR]  Process did not stay alive within 10s." -ForegroundColor Red
Write-Host "       Check $stdoutLog and $LogDir\app.log"
exit 1
