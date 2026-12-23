@echo off
setlocal
pushd "%~dp0"
set "sources=%~1"
if not defined sources set "sources=2"
"%USERPROFILE%\.local\bin\python3.11.exe" -m radar.replay --sources "%sources%"
set "result=%errorlevel%"
popd
if "%~1"=="" pause
exit /b %result%
