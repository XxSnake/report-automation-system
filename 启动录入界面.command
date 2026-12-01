#!/bin/bash
# 检测报告自动生成系统 · Mac 启动脚本（双击运行）
# 第一次运行：建虚拟环境 .venv、安装程序、在桌面放一个快捷方式；以后双击桌面上的快捷方式即可。

cd "$(dirname "$0")" || exit 1
REPO="$(pwd)"

fail() {
  echo
  echo "  ✗ $1"
  echo
  read -r -p "  按回车键关闭窗口……" _
  exit 1
}

[ -f pyproject.toml ] || fail "没有找到程序文件（pyproject.toml）。请在程序文件夹里双击“启动录入界面.command”，不要把它单独拷到别处。"

# 1. 第一次运行：建虚拟环境（需要 Python 3.11 或更新版本）
if [ ! -x ".venv/bin/python" ]; then
  echo "  第一次运行，正在准备运行环境（只需一次，约 1～2 分钟）……"
  PY=""
  for cmd in python3.13 python3.12 python3.11 python3; do
    if command -v "$cmd" >/dev/null 2>&1 && "$cmd" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PY="$cmd"
      break
    fi
  done
  [ -n "$PY" ] || fail "没有找到 Python 3.11 或更新版本。请从 https://www.python.org/downloads/ 下载安装后再双击本脚本。"
  "$PY" -m venv .venv || fail "创建虚拟环境失败。"
fi

# 2. 安装或更新程序（第一次运行、或程序更新后依赖有变化时）
if ! .venv/bin/python -c 'import os, sys; sys.exit(0 if os.path.getmtime(".venv/installed.txt") >= os.path.getmtime("pyproject.toml") else 1)' 2>/dev/null; then
  echo "  正在安装程序……"
  .venv/bin/python -m pip install -q --disable-pip-version-check -e . || fail "安装失败，请检查网络后重试。"
  date > .venv/installed.txt
fi

# 3. 桌面快捷方式（没有时创建）
SHORTCUT="$HOME/Desktop/检测报告系统.command"
if [ -d "$HOME/Desktop" ] && [ ! -e "$SHORTCUT" ]; then
  printf '#!/bin/bash\n# 检测报告自动生成系统的快捷方式；程序在：%s\nexec "%s/启动录入界面.command" "$@"\n' "$REPO" "$REPO" > "$SHORTCUT"
  chmod +x "$SHORTCUT"
  echo "  已在桌面创建快捷方式“检测报告系统”，以后双击它即可启动。"
fi

# 4. 打开系统：已在运行就直接打开浏览器；没有运行就在后台启动再打开浏览器（关闭本窗口不影响使用）
.venv/bin/python -m reportgen.web "$@" || fail "启动失败，请把上面的提示截图发给开发人员。"
echo
echo "  系统已在后台运行，可以关闭本窗口。需要退出时，点页面右上角的“退出系统”。"
