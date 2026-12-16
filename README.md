# CANoe 故障注入工具 v2.1

**可调布局与多信号示例** · Windows x64 · Python 3.12 · CANoe 仿真工程

支持拖动分隔条、保存窗口布局、紧凑模式与日志显隐。增加点火、门锁、车窗及发动机多信号示例，更新应用图标。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.1/CANoe-Fault-Injection-Tool-v2.1-Windows-x64.zip) · [本版操作说明](使用说明_2.1.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。拖动分隔条后重新打开工具，检查布局是否保持，按 F6 切换日志。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-12 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `a03346e1c11c8f6042329acdc5f32b3f96e2272f0033ffc6a6d021037d8b5bc3`。
