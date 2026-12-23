# Local AI Studio v1.0.11 — Manual Acceptance Report

Date: 2026-12-23
Build: v1.0.11 Portable, GitHub Actions run [51326530878](https://github.com/Jude-zero/Local-AI-Studio/actions/runs/51326530878)
Branch: `maintenance/v1.0.11`

## Result

**Core functional acceptance passed for the areas tested.** This is not a full release sign-off: history-page verification and final close/relaunch regression were explicitly skipped at the user's request. Child-process-tree isolation and narrower-window layout were also not independently verified.

## Passed

| Area | Result | Evidence |
|---|---|---|
| Four-button output toolbar | Pass | User confirmed labels fit and layout is acceptable. |
| Status placement | Pass | User confirmed status above the buttons. |
| Output drag-selection auto-copy | Pass | Two test lines plus Chinese text pasted back intact. |
| Input right-click paste | Pass | Pasted command manually executed; no auto-execution. |
| Persistent PowerShell variables | Pass | Variable retained across commands. |
| Persistent working directory | Pass | `$env:TEMP` location retained across commands. |
| Error recovery | Pass | Missing-path command returned exit code 1; next command succeeded. |
| Stop and restart session | Pass | `Start-Sleep -Seconds 600` interrupted; app reported session restarted; next command succeeded. |
| Ordinary permission token | Pass | `IS_ADMINISTRATOR=False`. |
| Elevated permission token | Pass | `IS_ADMINISTRATOR=True`. |
| Switch back to ordinary permission | Pass | `IS_ADMINISTRATOR=False`. |

## Not tested / intentionally skipped

- History Records page, refresh/open-folder/copy-selected-record actions and legacy history compatibility.
- Final application close/relaunch regression.
- Child-process-tree cleanup and isolation of unrelated PowerShell windows.
- Layout at narrower supported window widths.
- Independent checks of every shortcut (Ctrl+V, Shift+Insert, Ctrl+C, Ctrl+A), output Ctrl+C/Ctrl+A, output right-click behavior and history-saving toggle.

These items are **not** marked as passed and are not inferred from CI.

## Automated build

The latest workflow run `51326530878` completed successfully. Python compilation, VBScript validation, automated tests, Portable ZIP build and artifact upload passed.

## Release decision

- Keep changes on `maintenance/v1.0.11`.
- Do not merge to `main` or publish a formal GitHub Release without Jude's explicit approval.
- Treat v1.0.11 as core-functionally accepted with limited regression coverage, not as fully release-certified.
