# CANoe 故障注入工具 v2.4

**输入值、时间与顺序编辑** · Windows x64 · Python 3.12 · CANoe 仿真工程

活动故障表支持直接编辑输入值、计划开始和持续时间，支持按时长重算。支持拖动调整顺序、Shift 拖动调整同步组及 Ctrl+Z 撤销最近一次表格编辑。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.4/CANoe-Fault-Injection-Tool-v2.4-Windows-x64.zip) · [本版操作说明](使用说明_2.4.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。将第二段开始时间改为 12.5 秒，检查前段结束和末段开始是否相应更新。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-14 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `fe7d91398d8fe24ae8700060bb09f4997f5328992a614b4bacbd24536afb5ca3`。
