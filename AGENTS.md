# Codex Instructions

## Project identity
Local AI Studio is a Windows desktop workbench connecting ChatGPT-assisted workflows with a local PowerShell execution environment. Preserve the existing product positioning and public-release history.

## Before changes
- Read this file, README, CODEX_HANDOFF.md, relevant release plans, tests and Git status.
- Identify the exact reported defect and keep scope limited unless broader changes are explicitly requested.
- Preserve existing interaction baselines and documented acceptance criteria.

## Engineering rules
- Do not claim local Windows behavior is verified unless it was actually tested on Windows.
- Treat command execution and administrator sessions as security-sensitive.
- Do not silently change command execution, clipboard, history, session, UAC or data-retention behavior.
- Do not commit user data, local execution history, credentials or machine-specific paths unless intentionally documented as examples.

## Change control
- Prefer focused, reversible changes.
- Do not overwrite releases, tags, portable packages or accepted baselines.
- Do not change public/private visibility, licensing or release channels without authorization.
- Run relevant automated tests and clearly state what requires user-side Windows acceptance.

## Delivery report
List changed files, tests and results, Windows-only checks still required, release impact and risks.
