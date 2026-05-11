<#
.SYNOPSIS
  Show service status and recent log tail.
.PARAMETER Tail
  Number of log lines to show (default 30).
#>
param(
    [string]$PidFile,
    [string]$LogDir,
    [int]$Tail = 30
)

$RootDir = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $RootDir
if (-not $PidFile) { $PidFile = Join-Path $RootDir "app.pid" }
if (-not $LogDir)  { $LogDir  = Join-Path $RootDir "logs"   }
$logFile = Join-Path $LogDir "app.log"

Write-Host "===================================="
Write-Host " Attendance service status"
Write-Host "===================================="
Write-Host " Root: $RootDir"

if (Test-Path $PidFile) {
    $pidStr = (Get-Content -LiteralPath $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
    [int]$pidNum = 0
    if ($pidStr -and [int]::TryParse($pidStr, [ref]$pidNum)) {
        $proc = Get-Process -Id $pidNum -ErrorAction SilentlyContinue
        if ($null -ne $proc) {
            $uptime = (Get-Date) - $proc.StartTime
            Write-Host ("[STATE] RUNNING  PID={0}  Name={1}  Start={2:yyyy-MM-dd HH:mm:ss}  Uptime={3:dd\.hh\:mm\:ss}" -f `
                $proc.Id, $proc.ProcessName, $proc.StartTime, $uptime) -ForegroundColor Green
            Write-Host ("        Memory: {0:N1} MB    CPU: {1:N1} s" -f ($proc.WorkingSet64/1MB), $proc.CPU)
        } else {
            Write-Host "[STATE] STOPPED  (PID=$pidNum file exists but process is gone)" -ForegroundColor Yellow
        }
    } else {
        Write-Host "[STATE] PID file has invalid content: $pidStr" -ForegroundColor Yellow
    }
} else {
    Write-Host "[STATE] STOPPED  (no PID file)" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "------- Log -------"
Write-Host " Dir : $LogDir"
if (Test-Path $logFile) {
    Write-Host " File: $logFile"
    Write-Host ""
    Write-Host "------- last $Tail lines -------"
    Get-Content -LiteralPath $logFile -Tail $Tail -Encoding UTF8
} else {
    Write-Host " (no log file yet)"
    $stdoutLog = Join-Path $LogDir "stdout.log"
    if (Test-Path $stdoutLog) {
        Write-Host ""
        Write-Host "------- stdout.log (last $Tail lines) -------"
        Get-Content -LiteralPath $stdoutLog -Tail $Tail -Encoding UTF8
    }
}
