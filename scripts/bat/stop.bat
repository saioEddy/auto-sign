@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

rem ====================================================================
rem ??????? app.pid ????????
rem ====================================================================

cd /d "%~dp0..\.."
set "ROOT=%CD%"
set "PID_FILE=%ROOT%\app.pid"

if not exist "%PID_FILE%" (
    echo [INFO] ??? app.pid?????????
    call :kill_residual
    exit /b 0
)

set /p PID=<"%PID_FILE%"
if "%PID%"=="" (
    echo [WARN] app.pid ????????
    del /q "%PID_FILE%"
    call :kill_residual
    exit /b 0
)

tasklist /FI "PID eq %PID%" 2>nul | findstr /R /C:"^python" >nul
if errorlevel 1 (
    echo [WARN] PID=%PID% ??????? PID ???
    del /q "%PID_FILE%"
    call :kill_residual
    exit /b 0
)

echo [INFO] ?????? PID=%PID% ...
taskkill /F /PID %PID% /T >nul 2>&1
if errorlevel 1 (
    echo [ERR]  taskkill ???????????????
    exit /b 1
)

del /q "%PID_FILE%" 2>nul
echo [OK]   ??? PID=%PID%
exit /b 0


:kill_residual
rem ????wmic ??? Windows ?????? Invalid query??
rem for /f "tokens=2 delims=," %%i in (
rem     'wmic process where "name=''python.exe'' or name=''pythonw.exe''" get processid^,commandline /format:csv ^| findstr /I "main.py"'
rem ) do (
rem     echo [INFO] ?????? PID=%%i????? ...
rem     taskkill /F /PID %%i /T ^>nul 2^>^&1
rem )

rem ????? PowerShell ?? Get-CimInstance ? CommandLine??? main.py ? python ????
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -match 'main\.py' } | ForEach-Object { Write-Host ('[INFO] ?????? PID=' + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
goto :eof
