@echo off
rem Windows launcher for the report system: double-click to start.
rem
rem Keep this file ASCII-only. Chinese text inside a .bat file gets split and misread by cmd.exe
rem on Windows with a non-Chinese system language. All logic and Chinese messages live in
rem scripts\launcher_windows.ps1 (UTF-8 with BOM), which PowerShell reads correctly everywhere.
setlocal
cd /d "%~dp0"
if not exist "%~dp0pyproject.toml" goto not_in_repo
if not exist "%~dp0scripts\launcher_windows.ps1" goto not_in_repo
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launcher_windows.ps1" %*
exit /b %errorlevel%

:not_in_repo
rem This file was copied out of the program folder. Show a Chinese message via an encoded command
rem The argument is base64 of UTF-16LE PowerShell text. To read or change it:
rem   python -c "import base64,sys; print(base64.b64decode(sys.argv[1]).decode('utf-16-le'))" <base64>
rem   python -c "import base64,sys; print(base64.b64encode(open(sys.argv[1],encoding='utf-8').read().encode('utf-16-le')).decode())" msg.ps1
powershell -NoProfile -EncodedCommand VwByAGkAdABlAC0ASABvAHMAdAAgACcAJwAKAFcAcgBpAHQAZQAtAEgAbwBzAHQAIAAnACAAIADXACAA2Y8qTi9UqFIagSxngYk+ZShXC3qPXodl9k45WQj/cgBlAHAAbwByAHQALQBhAHUAdABvAG0AYQB0AGkAbwBuAC0AcwB5AHMAdABlAG0ACf/MkU1i/YDQj0yIAjAnACAALQBGAG8AcgBlAGcAcgBvAHUAbgBkAEMAbwBsAG8AcgAgAFIAZQBkAAoAVwByAGkAdABlAC0ASABvAHMAdAAgACcAIAAgACAAIAD3iw1OgYmKYoNbVVPscvdiMFJMaGKXFmIrUgRZGv8oVwt6j16HZfZOOVnMkcxT+1GDWwz/LHsATiFr0I9MiA5UGk/qgahSKFdMaGKXPmV9Wetfd2O5ZQ9fHCDAaEttpWJKVPt8334dIAIwJwAKAFcAcgBpAHQAZQAtAEgAbwBzAHQAIAAnACcACgBSAGUAYQBkAC0ASABvAHMAdAAgACcAIAAgAAlj3lZmjy6Vc1HtlZd641MnACAAfAAgAE8AdQB0AC0ATgB1AGwAbAAKAA==
exit /b 1
