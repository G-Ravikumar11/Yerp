@echo off
title Y ERP biometric set-up
cd /d "%~dp0"
rem The every-minute task needs an administrator: ask once (one "Yes" on the Windows prompt), then carry on.
rem No folder name is put inside brackets here: a folder like "biometric_sync (1)" would break an if ( ... ) block.
net session >nul 2>&1
if not errorlevel 1 goto admin
set "ME=%~f0"
set "ME=%ME:'=''%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%ME%' -Verb RunAs" 2>nul
if not errorlevel 1 exit /b
echo Right-click SETUP.bat and choose "Run as administrator".
pause
exit /b

:admin
echo Making the program (a few seconds, nothing is downloaded) ...
call "%~dp0build.bat" force
if errorlevel 1 goto failed
"%~dp0YerpBiometric.exe" --setup
echo.
pause
exit /b

:failed
pause
exit /b 1
