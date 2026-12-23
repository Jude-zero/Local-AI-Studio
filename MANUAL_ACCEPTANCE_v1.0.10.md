# v1.0.10 Portable — Manual Acceptance Checklist

> Run this checklist only after the v1.0.10 Portable ZIP is built from the final PR commit. These checks are intentionally grouped so Jude only needs to test once.

## 1. Download and clean extraction

- [ ] Open the repository's Actions tab and select the latest successful **Windows tests and Portable build** run for `maintenance/v1.0.10`.
- [ ] Download the `Local-AI-Studio-v1.0.10-portable` Actions artifact and extract the outer artifact ZIP.
- [ ] Inside it, locate `Local-AI-Studio-v1.0.10-portable.zip` and its `.sha256` sidecar; compare the inner ZIP hash with the sidecar.
- [ ] Extract the inner Portable ZIP to a new, separate folder.
- [ ] Confirm the package contains `LocalAIStudio.py`, `Start-LocalAIStudio.vbs`, `README.md`, `LICENSE`, and empty `Local-AI-Studio-Data` subfolders.
- [ ] Confirm there is no pre-existing `config.json`, report JSON, project, asset, output or log data in the package.

## 2. Startup and Python detection

- [ ] Double-click `Start-LocalAIStudio.vbs`; confirm the application starts without a console window.
- [ ] Confirm the title shows v1.0.10.
- [ ] Confirm first launch creates `Local-AI-Studio-Data` beside the application.
- [ ] Close and relaunch once to confirm saved settings are retained.
- [ ] If practical, test the launcher with Python Launcher available and with only a supported Python executable on PATH. A Python version below 3.10 should show an actionable version message.

## 3. Input and persistent PowerShell session

- [ ] Paste a multi-line command using the Paste button.
- [ ] Repeat using right-click paste, Ctrl+V and Shift+Insert.
- [ ] Confirm paste does not execute automatically.
- [ ] Confirm Enter executes and Shift+Enter inserts a new line.
- [ ] Run `$global:LAS_Test = 123`, then run `$global:LAS_Test`; confirm the value persists.
- [ ] Run `Get-Location`, change directory, and run it again; confirm the session retains its working directory.
- [ ] Run a command that produces an error, then run a normal command; confirm the session remains usable.

## 4. Clipboard copy

Run a command that produces multiple lines and Chinese text, for example:

```powershell
"中文剪贴板测试"
Get-Date
Get-Location
Get-ComputerInfo | Select-Object WindowsProductName
```

- [ ] Click **复制本次结果**, paste into Notepad and compare with the current task result.
- [ ] Click **复制全部输出**, paste into Notepad and compare with the visible output panel.
- [ ] Select one or more output lines, click **复制选中内容**, and verify only the selection is pasted.
- [ ] Confirm Chinese characters, line breaks, first/last lines and longer output are intact.
- [ ] Click the history report copy action and verify the report text can be pasted.
- [ ] Confirm the UI reports success only after clipboard read-back verification; if clipboard access is blocked, a visible error should appear.

## 5. History and privacy

- [ ] With **保存执行历史** enabled, run a command and confirm a new local report is created.
- [ ] Inspect a test report containing dummy values such as `password="dummy secret"`, `Bearer dummy.token.value`, `--api-key "dummy key value"` and JSON `api_key`; confirm those dummy secrets are redacted.
- [ ] Confirm ordinary output, paths and non-secret values remain readable.
- [ ] Disable **保存执行历史**, run another command and confirm no new report is created.
- [ ] Confirm disabling history does not delete existing reports.
- [ ] Re-enable history and confirm new reports are created again.

## 6. Administrator session

- [ ] Click **获取管理员权限**, cancel the UAC prompt and confirm the UI returns to normal state.
- [ ] Request administrator access again; confirm the request can be retried.
- [ ] If approved, accept UAC and confirm the elevated session is clearly identified.
- [ ] Switch back to normal session and confirm the two sessions are separate.

## 7. Stop and process-tree cleanup

- [ ] Start a child PowerShell process and wait for it from the main session:

```powershell
$p = Start-Process powershell.exe -ArgumentList '-NoProfile','-Command','Start-Sleep -Seconds 600' -PassThru
"CHILD_PID=$($p.Id)"
Wait-Process -Id $p.Id
```

- [ ] Record the displayed child PID, then click **停止并重启会话**.
- [ ] In the new session, run `Get-Process -Id <CHILD_PID> -ErrorAction SilentlyContinue`; confirm the child process is no longer running.
- [ ] Confirm the PowerShell session reconnects and normal commands work after restart.
- [ ] Confirm unrelated applications and PowerShell windows remain open.

## 8. Output management and final regression

- [ ] Confirm **清空输出** clears only the visible output and does not delete history reports.
- [ ] Generate a large amount of output; confirm the screen buffer is capped and shows the trimming notice.
- [ ] Confirm history reports remain available after screen output is cleared or trimmed.
- [ ] Confirm the application can close normally and relaunch.
- [ ] Confirm v1.0.9 remains available and unchanged.

## Result recording

Mark each item as **Pass**, **Fail** or **Not tested**. Do not mark GUI, UAC, real clipboard or process-tree checks as passed based only on GitHub Actions.
