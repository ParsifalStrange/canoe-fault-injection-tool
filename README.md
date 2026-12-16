# CANoe 故障注入工具 v2.3

**用例副本编辑与多信号同步** · Windows x64 · Python 3.12 · CANoe 仿真工程

在内存副本中新增、替换、删除步骤和信号，支持批量导出到新表。可将多个信号安排在同一计划时刻。实际同步能力由工程输入接口决定。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.3/CANoe-Fault-Injection-Tool-v2.3-Windows-x64.zip) · [本版操作说明](使用说明_2.3.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。打开 `06_双信号同步.csv` 并选择 SYNC-01，检查点火和车速都从 0 秒开始。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-14 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `841409a0325ea437dab5f1d8db85d75c3bcf417ac14aa4a9b1ad9aec06bf9537`。
