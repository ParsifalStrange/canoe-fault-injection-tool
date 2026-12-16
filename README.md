# CANoe 故障注入工具 v2.5

**CRC 与滚动计数器校验** · Windows x64 · Python 3.12 · CANoe 仿真工程

按 DBC 提示候选字段，支持 11 种 CRC 预设、自定义参数、计数器区间及 JSON 规则。支持 ASC、BLF 离线分析和 ASC 追加跟踪，提供实际值与期望值、异常筛选、逐帧 CSV 报告。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.5/CANoe-Fault-Injection-Tool-v2.5-Windows-x64.zip) · [本版操作说明](使用说明_2.5.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。打开“CRC 校验 → 运行示例”，核对 16 帧中有 11 帧通过、2 帧首帧、3 帧异常。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-15 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `0d763458c7827d0344be9c5a26679cb018e1f5b93e6ecad75db8772eb0a58d38`。
