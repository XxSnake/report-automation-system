# report-automation-system

检测报告自动生成系统：检测人员只录入原始读数和项目信息，系统自动完成计算，输出原始记录表（Excel）和检验检测报告（Word）。

首个报告类型：**民用建筑工程室内环境空气污染物浓度检测**（GB 50325-2020）。后续计划加入地基基础等报告。

## 文档

- [设计说明](docs/design.md)：架构、目录结构、模块约定、决策记录、路线图
- [室内空气检测业务规则](docs/report-types/indoor-air.md)
- [开发约定](AGENTS.md)：人、Claude、Codex 共用

## 快速开始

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

- 在新电脑上 `git clone` 仓库后，把这三个文件拷到仓库根目录下的 `data/` 文件夹即可。
- 没有 `settings.json` 时不能输出报告（会提示缺少哪些公司信息）；没有 Logo 时报告用灰色占位图并给出提示。
- `data/` 里还会保存项目文件（每个项目一个 JSON），需要时一并拷贝或备份。
- 设置文件的格式见 `reportgen/common/settings.py` 开头的说明。

## 状态

🚧 开发中。当前已完成室内空气检测的计算核心、录入数据保存、原始记录表（Excel）和检验检测报告（Word）输出，界面尚未开始，进度见[路线图](docs/design.md#10-路线图)。
