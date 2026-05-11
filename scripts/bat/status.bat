@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

rem ====================================================================
rem 状态脚本：调用 PowerShell 健康看板（含任务计划、健康度、日志策略）
rem ====================================================================

cd /d "%~dp0..\.."
set "ROOT=%CD%"
set "PS1=%ROOT%\scripts\ps1\status.ps1"

if not exist "%PS1%" (
    echo [ERR] status.ps1 not found: %PS1%
    exit /b 1
) 

powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Tail 20
if errorlevel 1 (
    echo [ERR] status dashboard failed.
    exit /b 1
) else (
    echo.
    echo [OK] status dashboard done.
)

endlocal
exit /b 0
