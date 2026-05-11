@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

rem ====================================================================
rem 启动脚本：后台拉起 main.py (pythonw)
rem 位置：项目根/scripts/bat/ 下
rem ====================================================================

rem 切到项目根：scripts\bat\ → 上两级
cd /d "%~dp0..\.."
set "ROOT=%CD%"

set "PID_FILE=%ROOT%\app.pid"
set "LOG_DIR=%ROOT%\logs"
set "OUT_LOG=%LOG_DIR%\stdout.log"
set "MAIN_PY=%ROOT%\main.py"
set "CONFIG=%ROOT%\config.yaml"

rem ---- 1. 检查是否已在运行 ----
if exist "%PID_FILE%" (
    set /p OLDPID=<"%PID_FILE%"
    if not "!OLDPID!"=="" (
        tasklist /FI "PID eq !OLDPID!" 2>nul | findstr /R /C:"^python" >nul
        if not errorlevel 1 (
            echo [INFO] 服务已在运行 ^(PID=!OLDPID!^)，无需重复启动。
            echo        如需重启请运行 restart.bat
            exit /b 0
        )
        echo [WARN] 发现残留 PID 文件 ^(PID=!OLDPID! 已不存在^)，将清理。
        del /q "%PID_FILE%"
    )
)

rem ---- 2. 准备日志目录 ----
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

rem ---- 3. 优先使用 pythonw 无窗口启动，回退到 python ----
where pythonw >nul 2>&1
if not errorlevel 1 (
    set "PY=pythonw"
) else (
    set "PY=python"
    echo [WARN] 未找到 pythonw，使用 python 启动，关闭终端会停止服务。
)

echo [INFO] 项目根: %ROOT%
echo [INFO] 日志目录: %LOG_DIR%
echo [INFO] PID 文件: %PID_FILE%
echo [INFO] 正在后台启动签到服务 ...

rem 旧实现（start /B 在某些场景下子进程会随父 cmd 退出，已弃用）：
rem start "qiandao" /B "%PY%" "%MAIN_PY%" --config "%CONFIG%" --log-dir "%LOG_DIR%" --pid-file "%PID_FILE%" >> "%OUT_LOG%" 2>&1

rem 新实现：通过 powershell Start-Process 真正脱离父进程，并把 PID 写入 app.pid
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$p = Start-Process -FilePath '%PY%' -ArgumentList @('%MAIN_PY%','--config','%CONFIG%','--log-dir','%LOG_DIR%','--pid-file','%PID_FILE%') -WindowStyle Hidden -WorkingDirectory '%ROOT%' -RedirectStandardOutput '%OUT_LOG%' -RedirectStandardError '%OUT_LOG%.err' -PassThru; Set-Content -LiteralPath '%PID_FILE%' -Value $p.Id -Encoding ASCII"

rem ---- 4. 等待 PID 文件出现，最多等 10 秒 ----
set /a TRY=0
:wait_pid
if exist "%PID_FILE%" goto pid_ready
set /a TRY+=1
if !TRY! GEQ 20 goto pid_timeout
ping -n 1 127.0.0.1 >nul
goto wait_pid

:pid_ready
set /p NEWPID=<"%PID_FILE%"
echo [OK]   启动成功 PID=!NEWPID!
echo        使用 status.bat 查看状态，stop.bat 停止。
exit /b 0

:pid_timeout
echo [ERR]  10 秒内未检测到 PID 文件，启动可能失败。
echo        请查看 %OUT_LOG% 及 %LOG_DIR%\app.log
exit /b 1
