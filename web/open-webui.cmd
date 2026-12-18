@echo off
rem Open the ECG-Gen WebUI directly (no server, no Python).
rem Web Serial works from file:// in Chrome/Edge. This script just picks a
rem browser that supports it, falling back to the system default browser.

setlocal
set "PAGE=%~dp0index.html"

set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "CHROME86=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
set "EDGE64=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "EDGE86=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"

if exist "%CHROME%" (
    start "" "%CHROME%" "%PAGE%"
    exit /b
)
if exist "%CHROME86%" (
    start "" "%CHROME86%" "%PAGE%"
    exit /b
)
if exist "%EDGE64%" (
    start "" "%EDGE64%" "%PAGE%"
    exit /b
)
if exist "%EDGE86%" (
    start "" "%EDGE86%" "%PAGE%"
    exit /b
)

start "" "%PAGE%"
