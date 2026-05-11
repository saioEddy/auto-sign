@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

rem ====================================================================
rem 状态脚本：显示运行状态 + 最近 30 行日志
rem ====================================================================

cd /d "%~dp0..\.."
set "ROOT=%CD%"
set "PID_FILE=%ROOT%\app.pid"
set "LOG_DIR=%ROOT%\logs"
set "LOG_FILE=%LOG_DIR%\app.log"

echo ====================================
echo  签到服务运行状态
echo ====================================
echo 项目根: %ROOT%

if exist "%PID_FILE%" (
    set /p PID=<"%PID_FILE%"
    if not "!PID!"=="" (
        tasklist /FI "PID eq !PID!" /FO LIST 2>nul | findstr /I "PID:" >nul
        if errorlevel 1 (
            echo [状态] 未运行 ^(PID=!PID! 文件存在但进程不在^)
        ) else (
            echo [状态] 运行中 PID=!PID!
            tasklist /FI "PID eq !PID!" /FO TABLE
        )
    ) else (
        echo [状态] PID 文件为空
    )
) else (
    echo [状态] 未运行 ^(无 PID 文件^)
)

echo.
echo ------- 日志路径 -------
echo  目录: %LOG_DIR%
if exist "%LOG_FILE%" (
    echo  文件: %LOG_FILE%
    echo.
    echo ------- 最近 30 行 -------
    powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG_FILE%' -Tail 30 -Encoding UTF8"
) else (
    echo  ^(暂无日志文件^)
)

endlocal
exit /b 0
