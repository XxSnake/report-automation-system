@echo off
chcp 65001 >nul
setlocal
rem 检测报告自动生成系统 · Windows 启动脚本（双击运行）
rem 第一次运行：建虚拟环境 .venv、安装程序、在桌面放一个快捷方式；以后双击桌面上的快捷方式即可。
title 检测报告自动生成系统
cd /d "%~dp0"

rem 1. 第一次运行：建虚拟环境（需要 Python 3.11 或更新版本）
if exist ".venv\Scripts\python.exe" goto install
echo   第一次运行，正在准备运行环境（只需一次，约 1～2 分钟）……
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo.
  echo   没有找到 Python 3.11 或更新版本。
  echo   请从 https://www.python.org/downloads/ 下载安装，安装时勾选“Add python.exe to PATH”，然后再双击本脚本。
  goto fail
)
%PY% -m venv .venv
if errorlevel 1 (
  echo   创建虚拟环境失败。
  goto fail
)

:install
rem 2. 安装或更新程序（第一次运行、或程序更新后依赖有变化时）
".venv\Scripts\python.exe" -c "import os, sys; sys.exit(0 if os.path.getmtime('.venv/installed.txt') >= os.path.getmtime('pyproject.toml') else 1)" >nul 2>&1
if not errorlevel 1 goto shortcut
echo   正在安装程序……
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -e .
if errorlevel 1 (
  echo   安装失败，请检查网络后重试。
  goto fail
)
echo installed> ".venv\installed.txt"

:shortcut
rem 3. 桌面快捷方式（没有时创建；桌面在 OneDrive 里也能找到）
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $p=Join-Path $d '检测报告系统.lnk'; if (-not (Test-Path $p)) { $s=(New-Object -ComObject WScript.Shell).CreateShortcut($p); $s.TargetPath='%~f0'; $s.WorkingDirectory='%~dp0'; $s.Description='检测报告自动生成系统'; $s.Save(); Write-Host '  已在桌面创建快捷方式“检测报告系统”，以后双击它即可启动。' }"

rem 4. 启动（会自动打开浏览器；关闭本窗口即停止）
".venv\Scripts\python.exe" -m reportgen.web %*
if errorlevel 1 (
  echo   程序异常退出，请把上面的提示截图发给开发人员。
  goto fail
)
exit /b 0

:fail
echo.
pause
exit /b 1
