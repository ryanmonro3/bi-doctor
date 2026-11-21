@echo off
rem Double-click to install or upgrade bi-doctor. Asks for administrator rights.
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell.exe -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-NoExit','-File','""%~dp0install.ps1""'"
