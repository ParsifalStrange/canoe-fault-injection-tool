# CANoe 故障注入工具 v2.3.1

**表格内编辑持续时间** · Windows x64 · Python 3.12 · CANoe 仿真工程

在活动故障表中双击持续时间，或选中单元格按 F2，支持秒与毫秒。调整单段时长后联动后续连续步骤，执行前可核对时间。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.3.1/CANoe-Fault-Injection-Tool-v2.3.1-Windows-x64.zip) · [本版操作说明](使用说明_2.3.1.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。把第一段持续时间改为 2500ms，检查表内显示 2.5 秒，原文件保持不变。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-14 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `98a4281c8b3b01256d8d1a6a4c601a007646703a9f68290d5e572d77bfcec944`。
