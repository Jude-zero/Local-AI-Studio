"""Expose startup diagnostics separately from the session event reader."""
import subprocess
import unittest

from test_task_lifecycle import HOST, studio


@unittest.skipUnless(HOST, "PowerShell required")
class HostStartup(unittest.TestCase):
    def test_clean_handshake(self):
        result = subprocess.run(
            [HOST, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-OutputFormat", "Text", "-Command", studio._bootstrap_argument(studio.BOOTSTRAP_PS)],
            input=b"QUIT\n", capture_output=True, timeout=25, creationflags=studio.CREATE_NO_WINDOW,
        )
        self.assertEqual((result.returncode, result.stdout.splitlines(), result.stderr),
                         (0, [studio.READY_PREFIX.encode()], b""),
                         f"stdout={result.stdout[:2000]!r} stderr={result.stderr[:3000]!r}")

    def test_startup_error_is_visible(self):
        failure = studio.BOOTSTRAP_PS.replace("Add-Type -ErrorAction Stop", "throw 'startup-diagnostic'\n    Add-Type -ErrorAction Stop", 1)
        result = subprocess.run(
            [HOST, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-OutputFormat", "Text", "-Command", studio._bootstrap_argument(failure)],
            input=b"QUIT\n", capture_output=True, timeout=25, creationflags=studio.CREATE_NO_WINDOW,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"startup-diagnostic", result.stderr)
        self.assertNotIn(studio.READY_PREFIX.encode(), result.stdout)
