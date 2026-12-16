# CANoe 故障注入工具 v2.0

**用例解析与分段执行** · Windows x64 · Python 3.12 · CANoe 仿真工程

从 CSV、XLSX、TXT 或粘贴文本解析步骤，依据 DBC 将变量名和常用别名映射到报文与信号。活动故障表按时序展示每次赋值。同一信号连续换值时保留最初的恢复值，支持最后一段保持到结束。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.0/CANoe-Fault-Injection-Tool-v2.0-Windows-x64.zip) · [本版操作说明](使用说明_2.0.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。导入 `01_车速分段.csv`，检查三个开始时刻依次为 0、10、11 秒。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-12 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `cd1614d132427d7d0fd4f697c1c7bc184a6080a608103590cea759738011c1e3`。
