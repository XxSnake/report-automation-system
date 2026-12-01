# report-automation-system

检测报告自动生成系统：检测人员只录入原始读数和项目信息，系统自动完成计算，输出原始记录表（Excel）和检验检测报告（Word）。

首个报告类型：**民用建筑工程室内环境空气污染物浓度检测**（GB 50325-2020）。后续计划加入地基基础等报告。

## 文档

- [设计说明](docs/design.md)：架构、目录结构、模块约定、决策记录、路线图
- [室内空气检测业务规则](docs/report-types/indoor-air.md)
- [开发约定](AGENTS.md)：人、Claude、Codex 共用

## 使用：在浏览器中录入

### 最简单：双击启动脚本

先安装 Python 3.11 或更新版本（<https://www.python.org/downloads/>；Windows 安装时勾选“Add python.exe to PATH”），然后在仓库文件夹里双击：

- **Windows**：`启动录入界面.bat`
- **Mac**：`启动录入界面.command`（如提示“无法打开”，在文件上点右键 →“打开”，确认一次即可）

> 请在仓库文件夹里双击，**不要把启动脚本单独拷到桌面**（它要和程序放在一起才能运行）。桌面上的快捷方式会在第一次运行时自动放好。

第一次双击会自动建虚拟环境、安装程序（约 1～2 分钟，需要联网），并在**桌面上放一个“检测报告系统”快捷方式**；
以后双击桌面上的快捷方式即可启动，浏览器会自动打开。关闭弹出的黑色窗口即停止。
`git pull` 更新程序后，脚本发现依赖有变化会自动重新安装。仓库文件夹移动位置后，在新位置双击一次启动脚本即可（Windows 会自动更新桌面快捷方式；Mac 需先删掉桌面上旧的快捷方式）。

### 手动启动（命令行）

需要 Python 3.11 或更新版本（Windows 安装时勾选“Add python.exe to PATH”）。
第一次使用时安装一次，以后每次只需“启动”一步。所有命令都在仓库根目录（`report-automation-system` 文件夹）里运行。

**Windows**（在仓库文件夹的地址栏输入 `cmd` 回车，打开命令行窗口）：

```bat
:: 第一次：建虚拟环境并安装
python -m venv .venv
.venv\Scripts\activate
pip install -e .

:: 以后每次启动
.venv\Scripts\activate
python -m reportgen.web
```

**Mac**（打开“终端”，`cd` 到仓库文件夹）：

```bash
# 第一次：建虚拟环境并安装
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 以后每次启动
source .venv/bin/activate
python -m reportgen.web
```

启动后会自动打开浏览器（没有打开时，复制窗口里显示的地址，如 `http://127.0.0.1:8000/`）。
服务只在本机运行，其他电脑访问不到；关闭命令行窗口或按 `Ctrl+C` 即停止。端口 8000 被占用时会自动换一个，以窗口显示的地址为准。

使用顺序：先到“设置”页填公司信息、上传 Logo、填固定仪器编号 → 新建项目 → 项目信息 → 房间布点 → 检测数据 → 仪器参数 → 预览与导出。
导出的原始记录表和报告同时保存在 `output/` 文件夹。

## 开发

```bash
pip install -e ".[dev]"
python -m pytest
```

## 本机设置（换电脑时要拷贝）

仓库是公开的，公司信息不入库，而是放在每台电脑本地的 `data/` 目录里（已被 `.gitignore` 忽略）：

```
report-automation-system/
└── data/
    ├── settings.json      公司名称、地址、邮编、电话、传真、Logo 文件名、固定仪器编号、各检测项目默认参数
    ├── logo_cover.png     报告封面 Logo
    └── logo_header.png    报告页眉 Logo
```

- 在新电脑上 `git clone` 仓库后，启动录入界面，在“设置”页点“导入本机设置”，选择之前保存的“本机设置.zip”，
  公司信息、Logo、仪器编号和默认参数一次导入（也可以手动把这三个文件拷到仓库根目录下的 `data/` 文件夹）。
- 这些信息只需设置一次：新建项目自动套用；先建项目后填设置的，打开项目时没填的仪器型号、编号也会自动补上。
  设置没填完时，项目列表页会提示还缺哪些。
- 录入界面固定使用程序文件夹下的 `data/` 和 `output/`，从桌面快捷方式或其他文件夹启动都一样。
- 没有 `settings.json` 时不能输出报告（会提示缺少哪些公司信息）；没有 Logo 时报告用灰色占位图并给出提示。
- `data/` 里还会保存项目文件（每个项目一个 JSON），需要时一并拷贝或备份。
- 这些设置可以在录入界面的“设置”页填写和上传，不必手改文件。
- 设置文件的格式见 `reportgen/common/settings.py` 开头的说明。

## 状态

🚧 开发中。室内空气检测已完成计算核心、录入数据保存、原始记录表（Excel）和检验检测报告（Word）输出、浏览器录入界面；模拟数据生成进行中，进度见[路线图](docs/design.md#10-路线图)。
