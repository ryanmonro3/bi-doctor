@echo off
rem Double-click to install or upgrade bi-doctor. Asks for administrator rights.
rem Windows PowerShell is started by its full path (cmd would look in this folder first),
rem and without the module path PowerShell 7 sets, which 5.1 cannot use.
setlocal
set "PSModulePath="
set "WINPS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%WINPS%" -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%WINPS%' -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-NoExit','-File','""%~dp0install.ps1""'"
