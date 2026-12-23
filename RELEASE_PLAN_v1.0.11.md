# Local AI Studio v1.0.11 — Development Plan

## Scope

Fix and refine the Windows terminal interaction based on Jude's v1.0.10 manual acceptance.

### LAS-010 — Task action layout and stop/restart visibility (P0)
- Keep Stop and Restart Session visible in a dedicated action row.
- Preserve copy and clear actions.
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
- Keep the existing explicit copy buttons.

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
- [ ] Jude's manual acceptance of the new build.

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
- GitHub Actions Run `51305778272` completed successfully: Python compilation, VBScript syntax, unit tests, Portable ZIP build and artifact upload all passed.
- Artifact: `Local-AI-Studio-v1.0.11-portable`, Artifact ID `17650603725`, expires 2027-03-23.
- Portable ZIP SHA-256: `9810b61a43434b3782b5e773749c664d0c87e5c7933f44ac89e2ba9d67b682e7`.
- Downloaded and inspected the artifact archive: expected package files and four empty data-directory markers only; no runtime JSON, logs, user reports, projects, assets or outputs.

## Delivery boundary
Keep this work on `maintenance/v1.0.11`. Do not merge to main, publish a formal GitHub Release, change repository visibility, or alter v1.0.9/v1.0.10 artifacts without Jude's explicit approval.
