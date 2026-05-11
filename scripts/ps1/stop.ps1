<#
.SYNOPSIS
  Stop the attendance service.
#>
param(
    [string]$PidFile
)

$ErrorActionPreference = "Stop"
$RootDir = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $RootDir
if (-not $PidFile) { $PidFile = Join-Path $RootDir "app.pid" }

function Kill-Residual {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match 'main\.py' } |
        ForEach-Object {
            Write-Host ("[INFO] Killing residual PID={0}" -f $_.ProcessId)
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
}

if (-not (Test-Path $PidFile)) {
    Write-Host "[INFO] No app.pid found, service may not be running." -ForegroundColor Yellow
    Kill-Residual
    exit 0
}

$pidStr = (Get-Content -LiteralPath $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
if (-not $pidStr) {
    Write-Host "[WARN] Empty app.pid, cleaning up." -ForegroundColor Yellow
    Remove-Item -LiteralPath $PidFile -Force
    Kill-Residual
    exit 0
}

[int]$pidNum = 0
if (-not [int]::TryParse($pidStr, [ref]$pidNum)) {
    Write-Host "[WARN] Invalid PID content: $pidStr" -ForegroundColor Yellow
    Remove-Item -LiteralPath $PidFile -Force
    Kill-Residual
    exit 0
}

$proc = Get-Process -Id $pidNum -ErrorAction SilentlyContinue
if ($null -eq $proc) {
    Write-Host "[WARN] PID=$pidNum already gone, removing PID file." -ForegroundColor Yellow
    Remove-Item -LiteralPath $PidFile -Force
    Kill-Residual
    exit 0
}

Write-Host "[INFO] Stopping PID=$pidNum ..."
try {
    Stop-Process -Id $pidNum -Force
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    Write-Host "[OK]   Stopped PID=$pidNum" -ForegroundColor Green
} catch {
    Write-Host "[ERR]  Stop failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
