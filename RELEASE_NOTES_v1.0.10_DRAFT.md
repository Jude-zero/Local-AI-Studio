# Local AI Studio v1.0.10 — Draft Release Notes

> Draft only. This version is not released. Local Windows manual acceptance is pending.

## Planned changes

### Reliability
- Use the native Windows Unicode clipboard API for copy operations and verify written content by reading it back.
- Separate copy actions for the current task result, all visible output, and selected output text.
- Add a visible clear-output action and cap the on-screen output buffer to prevent unbounded growth.
- Use a per-session random nonce for PowerShell protocol markers.
- Harden administrator-session socket setup and failure cleanup.
- Attempt to terminate the PowerShell session process tree when stopping or closing a session.

### Privacy
- Add best-effort redaction for common password, token, API key, Bearer credential, command-line secret and PEM private-key formats.
- Add a History-page switch to stop creating new execution reports. Existing reports are retained.
- Keep Portable ZIP contents on an explicit allowlist so local user data is excluded.

### Compatibility and delivery
- Require Python 3.10 or newer and improve launcher discovery through Python Launcher, PATH and common installation locations.
- Add Windows CI for syntax checks, regression tests and Portable ZIP creation.
- Add a repeatable Portable ZIP builder and SHA-256 sidecar.

## Before release

- Windows CI must pass on the final commit.
- Inspect the Portable ZIP and SHA-256 output.
- Jude must complete manual tests on the target Windows machine, including real clipboard paste, persistent PowerShell session, UAC, process-tree termination, launcher behavior and clean extraction.
- Do not merge this draft PR or publish a GitHub Release until Jude explicitly approves after manual acceptance.

## Known limitations

- Credential redaction is best-effort and cannot guarantee detection of every secret format.
- CI does not replace manual testing of GUI behavior, UAC prompts, real clipboard interactions or external process termination.
