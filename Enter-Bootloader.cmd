@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0tools\Test-M0.ps1" -Samples 3 -EnterUF2
set "result=%errorlevel%"
if not "%result%"=="0" echo Attack Radar: UF2 mode not verified. Check the board and close any serial monitor.
if /I not "%~1"=="--no-pause" pause
exit /b %result%
