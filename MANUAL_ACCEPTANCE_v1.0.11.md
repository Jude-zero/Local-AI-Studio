# Local AI Studio v1.0.11 — Manual Acceptance Checklist

> Status reflects only the tests actually performed by Jude on the downloaded v1.0.11 Portable build.

## 1. Download and build
- [x] Downloaded and launched the v1.0.11 Portable build.
- [x] Confirmed the updated toolbar layout in the desktop app.
- [x] GitHub Actions run [51326530878](https://github.com/Jude-zero/Local-AI-Studio/actions/runs/51326530878) passed compile, VBScript validation, automated tests, Portable build and artifact upload.

## 2. Toolbar and output
- [x] Four action buttons fit on one row with full labels.
- [x] Status appears above the buttons.
- [x] Output left-drag selection automatically copies selected text, including Chinese and multiple lines.
- [ ] Output Ctrl+C and Ctrl+A shortcuts.
- [ ] Output right-click behavior unchanged.
- [ ] Output remains read-only and does not accept paste.
- [ ] Copy current result and copy all output buttons.

## 3. Input
- [x] Input right-click paste works.
- [x] Pasted command does not execute automatically; manual execution succeeds.
- [ ] Ctrl+V and Shift+Insert paste.
- [ ] Input Ctrl+C and Ctrl+A.
- [ ] Enter and Shift+Enter behavior.

## 4. Persistent session and recovery
- [x] PowerShell variable persists across commands.
- [x] Working directory persists across commands.
- [x] A failing command does not break the session; next command succeeds.
- [x] Stop and Restart Session interrupts a long-running command and reconnects.
- [ ] Child-process-tree cleanup and unrelated PowerShell-window isolation.

## 5. Permissions
- [x] Ordinary session token reports `IS_ADMINISTRATOR=False`.
- [x] Elevated session token reports `IS_ADMINISTRATOR=True`.
- [x] Switching back to ordinary session reports `IS_ADMINISTRATOR=False`.

## 6. History and final regression
- [ ] History Records page and renamed actions.
- [ ] Existing history data compatibility.
- [ ] History-saving toggle and preservation of existing records.
- [ ] Final application close/relaunch regression.
- [ ] Narrow-window layout verification.

## Acceptance summary

Core tested functionality passed. History-page testing and final close/relaunch regression were skipped at the user's request. Other unchecked items remain unverified. See [MANUAL_ACCEPTANCE_REPORT_v1.0.11.md](MANUAL_ACCEPTANCE_REPORT_v1.0.11.md) for details.

Do not interpret unchecked items as passed. Do not merge to `main` or publish a formal Release without explicit approval.
