@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "aily_install_result=%errorlevel%"
if not "%aily_install_result%"=="0" pause >nul
exit /b %aily_install_result%
