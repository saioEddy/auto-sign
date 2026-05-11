@echo off
chcp 65001 >nul
setlocal

rem ====================================================================
rem 重启脚本：stop → 等 2 秒 → start
rem ====================================================================

echo [INFO] 正在重启签到服务 ...
call "%~dp0stop.bat"
ping -n 3 127.0.0.1 >nul
call "%~dp0start.bat"
endlocal
exit /b %errorlevel%
