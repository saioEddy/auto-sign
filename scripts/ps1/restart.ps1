<#
.SYNOPSIS
  Restart the attendance service (stop -> 2s -> start).
#>
Set-Location (Resolve-Path "$PSScriptRoot\..\..").Path

Write-Host "[INFO] Restarting attendance service ..."
& "$PSScriptRoot\stop.ps1"
Start-Sleep -Seconds 2
& "$PSScriptRoot\start.ps1"
