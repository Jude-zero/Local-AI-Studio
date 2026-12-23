# Local AI Studio v1.0.11 — Development Plan

## Scope

Fix and refine the Windows terminal interaction based on Jude's v1.0.10 manual acceptance.

### LAS-010 — Task action layout and stop/restart visibility (P0)
- Keep Stop and Restart Session visible in the bottom action row.
- Keep only the essential actions: 复制本次结果、复制全部输出、清空输出、停止并重启会话.
- Remove 复制选中内容 because output drag-selection already copies automatically.
- Place task status above the action row, right-aligned.
- Keep the bottom hint focused on mouse behavior: input right-click paste and output left-drag auto-copy.
- Verify process-tree stop/restart behavior and ensure unrelated PowerShell processes are not targeted.
- The in-app stop/restart control and child-process cleanup remain manual acceptance items.

### LAS-011 — Input/output interaction separation (P0)
Input area:
- Right-click, Ctrl+V and Shift+Insert paste.
- Ctrl+C copies selected input text.
- Ctrl+A selects all input text.
- Enter executes; Shift+Enter inserts newline.
- Pasting never executes automatically.

Output area:
- Read-only.
- Left-button drag selects text and automatically copies the selection on release.
- Ctrl+C copies selected text; Ctrl+A selects all output.
- No paste support.
- Do not add or override a right-click handler; preserve the widget/system's existing right-click behavior.
- Keep the existing essential copy buttons; omit the redundant selection-copy button.

### LAS-012 — Rename History Reports to History Records (P1)
- Navigation label: 历史记录.
- Page title and explanatory copy: 历史记录.
- Buttons: 刷新记录、打开记录文件夹、复制选中记录.
- Update relevant UI prompts, settings labels, help text and README.
- Do not rename the underlying reports directory, JSON files or data schema; preserve compatibility.

## Implementation status
- [x] Create isolated branch `maintenance/v1.0.11` from the reviewed v1.0.10 maintenance head.
- [x] Version string updated to 1.0.11.
- [x] Stop button moved into a dedicated visible control row.
- [x] Output selection auto-copy and Ctrl+C; Ctrl+A selection.
- [x] Input Ctrl+C and Ctrl+A; existing paste bindings retained.
- [x] Output right-click left untouched; output remains read-only and has no paste binding.
- [x] History UI wording updated.
- [x] README and Portable artifact naming updated.
- [x] Automated tests and Windows CI pass.
- [x] Build and inspect v1.0.11 Portable ZIP and SHA-256.
- [x] Core manual acceptance of the new build; see `MANUAL_ACCEPTANCE_REPORT_v1.0.11.md`.
- [ ] Full regression sign-off (history page, final relaunch, child-process isolation and narrow-window layout) — intentionally not completed.

## Manual acceptance status
Core areas tested by Jude passed: toolbar layout, output selection auto-copy, input right-click paste without auto-execution, persistent variable and working directory, error recovery, stop/restart, and ordinary/elevated permission switching. History page and final close/relaunch checks were skipped at Jude's request. Child-process isolation and narrow-window layout remain unverified. See `MANUAL_ACCEPTANCE_REPORT_v1.0.11.md`.

## Manual acceptance still required
- Stop button visibility at normal and narrower supported window sizes.
- Stop a long-running command; confirm session restarts.
- Stop a child process tree and confirm unrelated PowerShell windows remain alive.
- Input right-click/Ctrl+V/Shift+Insert paste; no auto execution.
- Input Ctrl+C and Ctrl+A.
- Output drag-select auto-copy; Ctrl+C; Ctrl+A.
- Output right-click remains unchanged; paste does nothing in output.
- Confirm Chinese, multiline and large output copy correctly.
- Verify all visible history labels and old JSON history compatibility.

## Build verification — 2026-12-23
- Latest GitHub Actions Run `51317637612` completed successfully after the layout-test update: Python compilation, VBScript syntax, all automated tests, Portable ZIP build and artifact upload passed.
- A second duplicate successful run `51317624895` was also produced for the same commit.
- Latest artifact: `Local-AI-Studio-v1.0.11-portable`, Artifact ID `17655472288`, size 24,822 bytes, expires 2027-03-23.
- CI status is green. Core desktop acceptance passed on 2026-12-23; full regression sign-off remains incomplete.

## Delivery boundary
Keep this work on `maintenance/v1.0.11`. Do not merge to main, publish a formal GitHub Release, change repository visibility, or alter v1.0.9/v1.0.10 artifacts without Jude's explicit approval.
