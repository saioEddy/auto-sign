<#
.SYNOPSIS
  Show service health and today's task overview.
.PARAMETER Tail
  Number of diagnostic log tail lines (default 20).
#>
param(
    [string]$PidFile,
    [string]$LogDir,
    [int]$Tail = 20
)

$RootDir = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $RootDir
if (-not $PidFile) { $PidFile = Join-Path $RootDir "app.pid" }
if (-not $LogDir)  { $LogDir  = Join-Path $RootDir "logs" }
$logFile = Join-Path $LogDir "app.log"
$today = Get-Date -Format "yyyy-MM-dd"
$dailyLogs = @()
if (Test-Path $LogDir) {
    $dailyLogs = @(Get-ChildItem -LiteralPath $LogDir -File -Filter "app.log.*" | Sort-Object LastWriteTime -Descending)
}

Write-Host "======================================================"
Write-Host " Attendance Service Health Dashboard"
Write-Host "======================================================"
Write-Host " Root      : $RootDir"
Write-Host " Date      : $today"
Write-Host " Log file  : $logFile"
Write-Host " Log policy: rotate daily, keep 7 days"
Write-Host (" Log files : current=app.log, history={0}" -f $dailyLogs.Count)
if ($dailyLogs.Count -gt 0) {
    Write-Host (" Latest    : {0}" -f $dailyLogs[0].Name)
}
Write-Host ""

$isRunning = $false
if (Test-Path $PidFile) {
    $pidStr = (Get-Content -LiteralPath $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
    [int]$pidNum = 0
    if ($pidStr -and [int]::TryParse($pidStr, [ref]$pidNum)) {
        $proc = Get-Process -Id $pidNum -ErrorAction SilentlyContinue
        if ($null -ne $proc) {
            $uptime = (Get-Date) - $proc.StartTime
            $isRunning = $true
            Write-Host ("[STATE] RUNNING  PID={0}  Name={1}  Start={2:yyyy-MM-dd HH:mm:ss}  Uptime={3:dd\.hh\:mm\:ss}" -f `
                $proc.Id, $proc.ProcessName, $proc.StartTime, $uptime) -ForegroundColor Green
            Write-Host ("        Memory: {0:N1} MB    CPU: {1:N1} s" -f ($proc.WorkingSet64 / 1MB), $proc.CPU)
        } else {
            Write-Host "[STATE] STOPPED  (PID file exists but process is gone)" -ForegroundColor Yellow
        }
    } else {
        Write-Host "[STATE] PID file has invalid content" -ForegroundColor Yellow
    }
} else {
    Write-Host "[STATE] STOPPED  (no PID file)" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "---------------- Today Task Overview ----------------"
if (-not (Test-Path $logFile)) {
    Write-Host "No app.log found yet." -ForegroundColor Yellow
} else {
    $allLines = Get-Content -LiteralPath $logFile -Encoding UTF8
    $todayLines = @($allLines | Where-Object { $_ -like "$today*" })

    if ($todayLines.Count -eq 0) {
        Write-Host "No log entries for today yet." -ForegroundColor Yellow
    } else {
        $planLine = $todayLines | Where-Object {
            $_ -match "services\.attendance_scheduler_service - .*?(work|off_work)/[^=]+=\d{2}:\d{2}:\d{2}"
        } | Select-Object -Last 1

        $startedLines = @($todayLines | Where-Object {
            $_ -match "\[INFO\] services\.attendance_scheduler_service - .*?\[(work|off_work)\].*?\[[^\]]+\].*?\d{2}:\d{2}:\d{2}"
        })
        $successLines = @($todayLines | Where-Object {
            $_ -match "\[INFO\] services\.attendance_scheduler_service - \[(work|off_work)\]\[[^\]]+\]"
        })
        $failedLines = @($todayLines | Where-Object {
            $_ -match "\[ERROR\] services\.attendance_scheduler_service - \[(work|off_work)\]\[[^\]]+\]"
        })
        $retryLines = @($todayLines | Where-Object {
            $_ -match "\[INFO\] services\.attendance_scheduler_service - .*?\[(work|off_work)\].*?\[[^\]]+\].*retry|重试|1次"
        })

        if ($planLine) {
            Write-Host "Plan status: generated" -ForegroundColor Green
            Write-Host ("Plan      : {0}" -f (($planLine -replace '^.*? - ', '').Trim()))
        } else {
            Write-Host "Plan status: not generated yet or no task today" -ForegroundColor Yellow
        }

        Write-Host ("Started   : {0}" -f $startedLines.Count)
        Write-Host ("Succeeded : {0}" -f $successLines.Count) -ForegroundColor Green
        Write-Host ("Failed    : {0}" -f $failedLines.Count) -ForegroundColor Red
        Write-Host ("Retry run : {0}" -f $retryLines.Count)

        if ($isRunning -and $planLine -and $startedLines.Count -eq 0) {
            Write-Host ""
            Write-Host "Health hint: process is healthy, waiting for planned execution time." -ForegroundColor Cyan
        }

        if ($failedLines.Count -gt 0) {
            Write-Host ""
            Write-Host "Recent failures:"
            $failedLines | Select-Object -Last 5 | ForEach-Object {
                Write-Host ("  - {0}" -f $_) -ForegroundColor Red
            }
        }
    }
}

Write-Host ""
Write-Host "---------------- Diagnostic Log Tail ----------------"
if (Test-Path $logFile) {
    Get-Content -LiteralPath $logFile -Tail $Tail -Encoding UTF8
} else {
    Write-Host "(no log file yet)"
}
