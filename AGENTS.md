# 开发约定（人、Claude、Codex 共用）

本项目由多人和多个 AI 助手交替开发。每次开始工作前：

1. 读 [`docs/design.md`](docs/design.md)：架构、目录结构、模块约定、决策记录、路线图；
2. 读要修改的报告类型的业务规则，如 [`docs/report-types/indoor-air.md`](docs/report-types/indoor-air.md)；
3. 运行测试，确认起点是绿的。

## 常用命令

```bash
pip install -e ".[dev]"   # 安装（含测试依赖）
python -m pytest          # 运行全部测试
```

## 规则

- **语言**：文档、注释、界面文字、提交说明用中文；代码标识符用英文。
- **计算**：一律用 `decimal.Decimal`，不要用 float 参与计算；修约只在输出时用 `reportgen.common.rounding.round_to`。
- **分层**：`calc.py` 只做计算（纯函数，不读写文件），`render.py` 只填模板不做计算。新增报告类型遵守 `docs/design.md` §7。
- **规范依据**：涉及标准条文的常量和公式，在代码注释或业务文档中写明规范编号和条文。
- **测试**：每个计算规则都要有测试；能用真实记录核对的，用脱敏后的真实数值核对（见 `tests/indoor_air/sample_data.py`）。
- **数据安全**：仓库是公开的。不要提交真实工程名称、委托单位、人员姓名、公司模板文件（本地 `templates/` 目录）或生成的报告。
- **文档同步**：改变了业务规则、架构或约定时，同一次提交里更新对应文档；重要决策追加到 `docs/design.md` §9；完成路线图条目时更新 §10 的状态。
- **待确认事项**：遇到规则不明确时，不要自行假设后悄悄实现。写进对应业务文档的"待确认"清单，并向用户提问。

## Git

- 不直接在 `main` 上开发：新建分支（如 `feat/indoor-air-render`），完成后发起 Pull Request 合并。
- 提交前测试必须全部通过。
- 一次提交只做一件事，提交说明写清"做了什么、为什么"。
