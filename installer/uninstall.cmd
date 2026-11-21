@echo off
rem Removes bi-doctor and keeps your data. Asks for administrator rights.
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell.exe -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-NoExit','-File','""%~dp0uninstall.ps1""'"
