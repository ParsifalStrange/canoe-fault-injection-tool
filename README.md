# CANoe 故障注入工具 v2.2

**手动队列、用例库与日志** · Windows x64 · Python 3.12 · CANoe 仿真工程

支持一次准备多条手动输入、拖动排序、批量导入文件和勾选用例执行。增加执行过程记录与 CANoe Write 日志，便于区分手动恢复、用例结束与故障中断。

[下载本版 Windows 免安装包](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases/download/v2.2/CANoe-Fault-Injection-Tool-v2.2-Windows-x64.zip) · [本版操作说明](使用说明_2.2.txt) · [全部版本](https://github.com/ParsifalStrange/canoe-fault-injection-tool/releases)

## 快速体验

解压完整的 Windows 包，双击 `Start-CANoe-Tool.cmd`。使用 `05_批量选择示例.csv` 打开用例库，选择两条用例，检查批次和执行顺序。

源码归档不带运行环境。开发时可在 Windows 上用 Python 3.12 创建虚拟环境，安装 `requirements.txt` 后从仓库根目录启动 `python -m app.main`。

连接已安装并授权的 CANoe 时使用 Simulated Bus。离线演练可以检查输入计划。实际功能结果需要结合工程输出单独判定。

## 版本存档

本标签对应 2026-12-14 的本地版本。通过版本标签可对比源码、示例与测试。Windows 包 SHA-256 为 `1fd9dbeec438ef8796fd41f9228a470f357c0d9dfdd1eb175559b34f33429d89`。
