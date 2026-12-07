@echo off
rem WPS preview check: can WPS convert reports to PDF in the background?
rem Diagnostic for the planned "preview report in the browser" feature.
rem Keep this file ASCII-only (see the note in the launcher .bat). Logic and messages are in
rem scripts\wps_preview_check.ps1 (UTF-8 with BOM).
setlocal
cd /d "%~dp0"
if not exist "%~dp0scripts\wps_preview_check.ps1" (
  echo scripts\wps_preview_check.ps1 not found. Run this file inside the program folder.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\wps_preview_check.ps1"
