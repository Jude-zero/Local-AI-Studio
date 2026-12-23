# Local AI Studio v1.0.11 — Manual Acceptance Checklist

> Download only after reviewing the successful v1.0.11 Actions run. Keep this test to one consolidated manual pass.

## 1. Download and verify
- [ ] Open [successful Windows CI run](https://github.com/Jude-zero/Local-AI-Studio/actions/runs/51317637612).
- [ ] Download artifact `Local-AI-Studio-v1.0.11-portable`.
- [ ] Extract the outer artifact ZIP; locate the inner Portable ZIP and its `.sha256` sidecar.
- [ ] Verify inner Portable ZIP SHA-256 equals:
  `9810b61a43434b3782b5e773749c664d0c87e5c7933f44ac89e2ba9d67b682e7`.
- [ ] Extract the inner ZIP into a new separate folder. Confirm the app files and empty data directories are present, with no config, report, project, asset, output or log data.

## 2. Launch and baseline
- [ ] Double-click `Start-LocalAIStudio.vbs`; confirm title shows v1.0.11.
- [ ] Confirm data directory is created beside the app.
- [ ] Relaunch once and confirm it starts normally.
- [ ] Run a simple PowerShell command and a multiline command.

## 3. Input behavior
- [ ] Paste using the Paste button.
- [ ] Paste using right-click, Ctrl+V and Shift+Insert.
- [ ] Confirm paste never executes automatically.
- [ ] Confirm Enter executes and Shift+Enter inserts a newline.
- [ ] Select input text and press Ctrl+C; paste into Notepad.
- [ ] Press Ctrl+A in input; confirm all input text is selected.

## 4. Output behavior
- [ ] Run a command producing multiline Chinese output, e.g. `"中文复制测试"; Get-Date; Get-Location`.
- [ ] Drag-select output with the left mouse button; paste into Notepad and confirm selection was automatically copied.
- [ ] Select output and press Ctrl+C; confirm it copies only the selected text.
- [ ] Press Ctrl+A in output; confirm all output is selected.
- [ ] Confirm output is read-only and does not accept paste.
- [ ] Right-click output; confirm the app has not introduced a custom paste action or changed right-click behavior.
- [ ] Test explicit buttons: 复制本次结果、复制全部输出.
- [ ] Confirm the toolbar has four buttons in one row; 就绪 status appears above the buttons; 复制选中内容 button is absent.
- [ ] Confirm the bottom hint only explains mouse behavior: input right-click paste and output left-drag auto-copy.
- [ ] Confirm Chinese, line breaks, first/last lines and longer output remain intact.

## 5. Stop/restart layout and process cleanup
- [ ] Confirm 停止并重启会话 is visible at normal window size.
- [ ] Resize the window narrower; confirm the stop button remains visible or is reachable without being clipped.
- [ ] Start a long-running command, then click 停止并重启会话.
- [ ] Confirm the current command is interrupted and the PowerShell session reconnects.
- [ ] If practical, start a child PowerShell process and confirm it exits after stop/restart.
- [ ] Confirm unrelated PowerShell windows and applications remain running.

## 6. History records and compatibility
- [ ] Confirm navigation and page title use 历史记录.
- [ ] Confirm buttons read 刷新记录、打开记录文件夹、复制选中记录.
- [ ] Confirm existing v1.0.10 JSON history records remain visible and can be copied.
- [ ] Disable history saving, run a command, and confirm no new record is created.
- [ ] Confirm disabling history does not delete existing records.

## 7. Final regression
- [ ] Ordinary and administrator PowerShell sessions work.
- [ ] Existing paste shortcuts, Enter/Shift+Enter behavior and persistent session are not broken.
- [ ] Command errors do not break the session.
- [ ] Application closes and relaunches normally.
- [ ] v1.0.9 and v1.0.10 release assets remain unchanged.

Record each item as Pass, Fail or Not tested. GitHub Actions success does not replace these desktop checks.
