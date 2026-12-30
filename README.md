# Local AI Studio

**A lightweight Windows desktop terminal for ChatGPT-assisted local execution.**

**v1.0.12 · Windows 便携版**

建议解压到新的可写目录，保留旧版目录以便回退。云端 102 项自动化测试通过。Windows PowerShell 5.1、UAC 提权和真实系统剪贴板仍待 Windows 实机验证。

Local AI Studio runs PowerShell commands on your own Windows computer and returns the output to your ChatGPT workflow. It uses a persistent PowerShell session and does not require an API key.

## 中文介绍

Local AI Studio 是一款面向 ChatGPT 的 Windows 本地执行终端。它将 ChatGPT 与本地 Windows 环境连接起来，让 ChatGPT 生成的 PowerShell 命令能够在用户电脑上执行，再把执行结果返回给 ChatGPT。

### 核心功能

- **持续会话**：普通 PowerShell 会话持续运行，变量和当前目录可跨命令保留。
- **命令执行**：执行 ChatGPT 生成的 PowerShell 命令。
- **实时输出**：显示命令输出、错误信息、退出码和耗时。
- **快速粘贴**：支持粘贴按钮、鼠标右键、Ctrl+V 和 Shift+Insert。
- **快捷执行**：Enter 执行，Shift+Enter 换行。
- **结果复制**：本次结果仅复制完整交付的已结束任务，包含状态、退出码和耗时。全部输出从上次清空起累计，独立于屏幕裁剪，超过 16,777,216 个字符时拒绝不完整复制。复制后回读系统剪贴板验证。
- **历史记录**：可查看本地执行记录，也可关闭后续历史保存。
- **管理员权限**：通过 Windows UAC 请求独立的管理员 PowerShell 会话。
- **会话管理**：停止并重启会话；停止时会尝试终止该会话的子进程树。

### 软件要求

- Windows 10 或 Windows 11。
- Python 3.10 或更高版本，建议 64 位，并在安装时包含 Tcl/Tk。
- Windows PowerShell 5.1。

### 下载与启动

1. 下载仓库源码 ZIP，或下载本版本 CI 生成的 Portable ZIP。
2. 安装 Python 3.10 或更高版本，并确保包含 Tcl/Tk。
3. 将 ZIP 完整解压到一个独立文件夹。
4. 双击 `Start-LocalAIStudio.vbs` 启动。启动器优先使用 Python Launcher（`py.exe`），否则检查 PATH 和常见安装目录。
5. 首次启动会在程序同级创建 `Local-AI-Studio-Data` 数据目录。

如果检测到的 Python 版本低于 3.10，程序会显示版本提示。若 Python 安装不包含 Tkinter/Tcl-Tk，需重新运行 Python 安装程序并添加相应组件。

### 基本使用

1. 在 ChatGPT 中描述任务并检查生成的 PowerShell 命令。
2. 将命令粘贴到 Local AI Studio 输入区。
3. 按 Enter 执行；需要换行时按 Shift+Enter。
4. 查看右侧输出，根据需要复制本次结果、全部输出或选中的文本。
5. 将结果粘贴回 ChatGPT，继续下一步。

### 数据与隐私

- 配置、项目、素材、输出和历史记录默认保存在程序同级的 `Local-AI-Studio-Data` 文件夹。
- 历史报告可能包含执行命令和命令输出。软件会对常见密码、Token、API Key、Bearer Token、命令行凭据参数和 PEM 私钥内容进行尽力脱敏，但不能保证识别所有秘密格式。
- 可在“历史记录”页面关闭后续执行历史保存。关闭不会删除已有报告。
- Portable ZIP 只包含程序文件、说明、许可证和空数据目录标记，不应包含用户自己的配置、报告、项目、素材或输出。
- 不要将 `Local-AI-Studio-Data` 上传到公开仓库或分享给他人。
- 本软件会执行用户提交的本地命令。执行未知或不可信命令前，请先检查命令内容；管理员会话尤其需要谨慎。

## English

### Requirements

- Windows 10 or Windows 11.
- Python 3.10 or newer; 64-bit is recommended and Tcl/Tk must be installed.
- Windows PowerShell 5.1.

### Features

| Feature | Description |
|---|---|
| Persistent session | Keep PowerShell variables and working directory between commands. |
| Command execution | Run PowerShell commands locally. |
| Output capture | Display output, errors, exit code and elapsed time. |
| Clipboard | Input area supports paste shortcuts; read-only output area auto-copies text selections and supports Ctrl+C. Output right-click behavior is unchanged. |
| History reports | Browse local execution records and disable future report saving. |
| Administrator session | Request a separate elevated session through Windows UAC. |
| Process cleanup | Stop the PowerShell session and attempt to terminate its child process tree. |

### Launch

1. Extract the complete source or Portable ZIP to a folder.
2. Install Python 3.10+ with Tcl/Tk.
3. Double-click `Start-LocalAIStudio.vbs`. It prefers `py.exe -3`, then checks `python.exe` on PATH and common installation folders.
4. Runtime data is created beside the application in `Local-AI-Studio-Data`.

### Privacy

Execution reports can contain commands and output. Common credential patterns are redacted on a best-effort basis, which is not a guarantee that every secret will be detected. Disable history saving in the History page to stop creating new reports; existing reports are not deleted. Do not share the local data folder or include it in public uploads.

## License

This project is licensed under the MIT License.

**Local AI Studio — ChatGPT thinks. Your local computer executes.**
