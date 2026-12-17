"""扫描手写原始记录 → 识别 → 生成 RS 软件的 .JY 数据文件（docs/scan-to-jy.md）。

识别由 Claude 看图完成（技能 .claude/skills/scan-to-jy），这里只做不需要“看”的部分：
把扫描件切成放大的行图便于识别（prepare），核对识别结果（check），生成 .JY（build）。
"""
