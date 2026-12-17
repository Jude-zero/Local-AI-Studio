# Codex Handoff — Local AI Studio

> 给后续接手本项目的 Codex：开始工作前先完整阅读本文、`README.md`、`.gitignore`、`LocalAIStudio.py` 和 `Start-LocalAIStudio.vbs`。请以仓库当前代码为准，不要依赖聊天记录中的猜测。

## 当前状态

- 当前版本：v1.0.9，已有 GitHub Release。
- 当前仓库：Private。未经 Jude 明确同意，不要改成 Public。
- v1.0.9 已在用户电脑上实际启动，并完成持续会话、命令执行、粘贴与回车、普通/管理员权限会话、输出返回、错误恢复及长任务停止/重启等手工测试。后续修改必须避免破坏这些已验证能力。
- 本轮只做必要的兼容性修复、发布检查和打包，不要借机大规模重构或增加新功能。

## 后续处理目标

### 1. 修复启动器的 Python 检测

当前 `Start-LocalAIStudio.vbs` 将 Python 固定定位到：

`%LOCALAPPDATA%\\Programs\\Python\\Python312\\python.exe`

但 README 目前只写了“Python 3”，说明与实际启动条件不一致。请：

- 先检查主程序实际使用的语法、标准库和第三方依赖，确认合理的 Python 支持版本范围。
- 让启动器可靠地检测并调用受支持的 Python，而不是依赖某一个固定安装路径。
- 检测失败时显示清楚、可操作的提示，不要静默退出或只闪一下命令窗口。
- 不要为了兼容而未经验证地宣称支持所有 Python 3 版本。

### 2. 同步 README

明确 Windows 版本、Python 版本要求、启动步骤、数据目录位置，以及首次启动时需要注意的事项。中英文说明保持一致，不要写入未经验证的功能承诺。

### 3. 检查 Portable ZIP

Portable 包应包含程序文件，以及可用的数据目录结构：

```text
Local-AI-Studio/
├─ LocalAIStudio.py
├─ Start-LocalAIStudio.vbs
├─ README.md
├─ LICENSE
└─ Local-AI-Studio-Data/
   ├─ assets/
   ├─ outputs/
   ├─ projects/
   └─ reports/
```

- 保留目录结构，确保首次启动时程序能正确找到或创建数据目录。
- ZIP 中只放空目录占位文件和必要的默认文件；不要打包用户自己的项目、素材、输出、报告、配置、日志或其他个人数据。
- 保留 `.gitignore` 对运行数据的保护；不要把用户运行数据提交到 Git。
- 检查 ZIP 解压后可直接按 README 启动，不要要求用户手动移动文件或修改源码路径。

### 4. 安全与公开前检查

- 检查是否意外包含 API Key、密码、令牌、个人路径、机器信息、私人数据或调试文件。
- 检查管理员权限启动和普通权限会话的边界，不要降低现有安全提示。
- 检查 README、LICENSE、源码和 Release 说明是否一致。
- 不要把用户的本地数据目录上传到仓库或 Release。

## 回归验收

至少检查以下现有能力没有退化：

1. 软件可从 Portable ZIP 解压目录正常启动。
2. 普通 PowerShell 持续会话可连续执行命令，并保留会话状态。
3. 输入框支持粘贴按钮、鼠标右键粘贴和 Ctrl+V；Enter 执行，Shift+Enter 换行。
4. 输出、错误信息、退出码和耗时能正常显示；复制结果可用。
5. 普通权限与管理员权限会话能正确区分。
6. 命令出错后会话仍可继续使用；停止长任务及重启会话正常。
7. 交互式输入不会被错误地混入命令输出或历史报告。
8. 数据目录能正常创建和读写，且用户数据不会进入源码仓库或发布 ZIP。

对无法自动化的项目，请明确标注为手工测试，不要声称已经测试通过。

## 交付要求

- 在独立分支完成修改，保留现有 v1.0.9 和其 Release，不要覆盖或删除。
- 完成后给出变更摘要、Python 支持版本依据、测试结果、Portable ZIP 文件及 SHA-256、建议的 v1.0.10 Release Notes。
- 不要自行发布新 Release，不要修改仓库可见性。等 Jude 检查并明确同意后，再进行发布及公开仓库操作。
- 最后提供一份简短的 GitHub 开源操作说明，逐步指导 Jude 将仓库从 Private 改为 Public，并说明公开后源码、提交历史和 Release 附件都会对公众可见。
