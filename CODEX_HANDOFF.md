# Codex Handoff — Local AI Studio

## Current maintenance target: v1.0.11

- Branch: `maintenance/v1.0.11`
- Plan: [RELEASE_PLAN_v1.0.11.md](RELEASE_PLAN_v1.0.11.md)
- Base: reviewed `maintenance/v1.0.10` branch head, including manual acceptance notes.
- Scope: LAS-010 stop-button layout; LAS-011 isolated terminal-style input/output interactions; LAS-012 rename History Reports UI to History Records.
- Read `RELEASE_PLAN_v1.0.11.md` before continuing. Do not redo completed items.
- User explicitly requires: input focuses on paste; output focuses on copy. Input right-click pastes. Output left-drag selection auto-copies and Ctrl+C copies; output is read-only and has no paste. Do not add or override output right-click behavior.
- Preserve existing history JSON schema and reports folder for backward compatibility; only user-facing labels change.
- Keep v1.0.9 and v1.0.10 artifacts unchanged.
- Do not merge to main, publish a formal Release, or change repository visibility without Jude's explicit approval.

