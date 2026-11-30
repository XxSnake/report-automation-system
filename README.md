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

## 状态

🚧 开发中。当前已完成室内空气检测的计算核心、录入数据保存和原始记录表输出（Excel），检验检测报告和界面尚未开始，进度见[路线图](docs/design.md#10-路线图)。
