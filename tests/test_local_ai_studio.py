import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import LocalAIStudio


class ProcessTreeTests(unittest.TestCase):
    def test_windows_stop_targets_only_session_pid_tree(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        class FakeProcess:
            pid = 43210
            def poll(self):
                return None
            def wait(self, timeout=None):
                return 0
            def kill(self):
                raise AssertionError("taskkill success should avoid fallback kill")

        process = FakeProcess()
        with patch.object(LocalAIStudio.os, "name", "nt"), patch.object(
            LocalAIStudio.subprocess, "run", return_value=SimpleNamespace(returncode=0)
        ) as run:
            LocalAIStudio.PowerShellSession._terminate_process_tree(process)
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["taskkill.exe", "/PID"])
        self.assertEqual(command[2], "43210")
        self.assertIn("/T", command)
        self.assertIn("/F", command)


class ConfigurationTests(unittest.TestCase):
    def test_config_round_trip_is_atomic_and_preserves_values(self):
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            values = LocalAIStudio.default_config()
            values["save_history_reports"] = False
            with patch.object(LocalAIStudio, "app_config_dir", return_value=folder):
                LocalAIStudio.save_config(values)
                loaded = LocalAIStudio.load_config()
            self.assertFalse(loaded["save_history_reports"])
            self.assertTrue((folder / "config.json").is_file())
            self.assertFalse((folder / "config.json.tmp").exists())

    def test_report_save_redacts_and_can_be_disabled(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            app = object.__new__(LocalAIStudio.LocalAIStudio)
            app.cfg = {"reports_dir": temporary, "save_history_reports": True}
            task = {
                "id": "redaction-test",
                "command": 'password="sample secret"',
                "output": "Authorization: Bearer sample.token.value",
                "started_perf": 1.0,
            }
            app._save_report(task)
            reports = list(Path(temporary).glob("*.json"))
            self.assertEqual(len(reports), 1)
            saved = json.loads(reports[0].read_text(encoding="utf-8"))
            self.assertNotIn("sample secret", saved["command"])
            self.assertNotIn("sample.token.value", saved["output"])
            self.assertNotIn("started_perf", saved)

        with tempfile.TemporaryDirectory() as temporary:
            app = object.__new__(LocalAIStudio.LocalAIStudio)
            app.cfg = {"reports_dir": temporary, "save_history_reports": False}
            app._save_report(task)
            self.assertEqual(list(Path(temporary).glob("*.json")), [])


    def test_invalid_config_is_preserved_and_warns(self):
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            config = folder / "config.json"
            config.write_text("{ invalid json", encoding="utf-8")
            with patch.object(LocalAIStudio, "app_config_dir", return_value=folder), patch.object(
                LocalAIStudio.messagebox, "showwarning"
            ) as warning:
                loaded = LocalAIStudio.load_config()
            self.assertTrue(config.exists())
            self.assertTrue(loaded["save_history_reports"])
            warning.assert_called_once()


    def test_directory_creation_errors_are_reported(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocker = root / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            cfg = {
                "data_dir": str(blocker / "data"),
                "projects_dir": str(root / "projects"),
                "outputs_dir": str(root / "outputs"),
                "reports_dir": str(root / "reports"),
                "assets_dir": str(root / "assets"),
            }
            errors = LocalAIStudio.ensure_dirs(cfg)
            self.assertTrue(any("data_dir" in error for error in errors))
            self.assertTrue((root / "projects").is_dir())


class ProtocolTests(unittest.TestCase):
    def test_bootstrap_uses_all_session_specific_markers(self):
        tokens = LocalAIStudio.protocol_tokens("test-nonce")
        script = (
            LocalAIStudio.BOOTSTRAP_PS
            .replace(LocalAIStudio.DONE_PREFIX, tokens["done"])
            .replace(LocalAIStudio.ERROR_PREFIX, tokens["error"])
            .replace(LocalAIStudio.PROMPT_PREFIX, tokens["prompt"])
            .replace(LocalAIStudio.READY_PREFIX, tokens["ready"])
        )
        for token in tokens.values():
            self.assertIn(token, script)
        for fixed in (
            LocalAIStudio.DONE_PREFIX,
            LocalAIStudio.ERROR_PREFIX,
            LocalAIStudio.PROMPT_PREFIX,
            LocalAIStudio.READY_PREFIX,
        ):
            self.assertNotIn(fixed, script)


    def test_session_protocol_tokens_are_unique(self):
        first = LocalAIStudio.protocol_tokens("nonce-one")
        second = LocalAIStudio.protocol_tokens("nonce-two")
        self.assertTrue(set(first.values()).isdisjoint(set(second.values())))
        self.assertIn("nonce-one", first["ready"])
        self.assertIn("nonce-two", second["done"])


class RedactionTests(unittest.TestCase):
    def redact(self, value):
        return LocalAIStudio.LocalAIStudio._redact(value)

    def test_bearer_token_is_hidden(self):
        result = self.redact("Authorization: Bearer abc.def.ghi")
        self.assertNotIn("abc.def.ghi", result)
        self.assertIn("Bearer <已隐藏>", result)

    def test_assignment_with_quoted_value_is_hidden(self):
        result = self.redact('password="long secret value" token: abc123')
        self.assertNotIn("long secret value", result)
        self.assertNotIn("abc123", result)
        self.assertEqual(result.count("<已隐藏>"), 2)

    def test_command_line_secret_argument_is_hidden(self):
        result = self.redact('tool.exe --token "secret with spaces" --api-key=abc123')
        self.assertNotIn("secret with spaces", result)
        self.assertNotIn("abc123", result)

    def test_json_credential_is_hidden(self):
        result = self.redact('{"api_key": "abc123", "region": "west"}')
        self.assertNotIn("abc123", result)
        self.assertIn("west", result)

    def test_private_key_body_is_hidden(self):
        result = self.redact("-----BEGIN PRIVATE KEY-----\nprivate-material\n-----END PRIVATE KEY-----")
        self.assertNotIn("private-material", result)
        self.assertIn("<已隐藏>", result)

    def test_non_secret_text_is_preserved(self):
        original = "普通输出 C:\\Projects\\NAS --mode fast region=west"
        self.assertEqual(self.redact(original), original)


if __name__ == "__main__":
    unittest.main()


class SelectionCopyTests(unittest.TestCase):
    def test_copy_selection_uses_verified_system_clipboard(self):
        from unittest.mock import Mock, patch

        widget = Mock()
        widget.tag_ranges.return_value = ("1.0", "1.8")
        widget.get.return_value = "selected"
        app = object.__new__(LocalAIStudio.LocalAIStudio)
        app.task_status = Mock()
        with patch.object(LocalAIStudio, "set_system_clipboard_text") as clipboard:
            self.assertTrue(app._copy_selection(widget))
        clipboard.assert_called_once_with("selected")
        app.task_status.configure.assert_called_once()

    def test_copy_selection_without_selection_does_not_touch_clipboard(self):
        from unittest.mock import Mock, patch

        widget = Mock()
        widget.tag_ranges.return_value = ()
        app = object.__new__(LocalAIStudio.LocalAIStudio)
        with patch.object(LocalAIStudio, "set_system_clipboard_text") as clipboard:
            self.assertFalse(app._copy_selection(widget, silent=True))
        clipboard.assert_not_called()

    def test_task_layout_uses_four_actions_with_status_above(self):
        source = (ROOT / "LocalAIStudio.py").read_text(encoding="utf-8")
        self.assertIn('status_row = tk.Frame(output_actions', source)
        self.assertIn('status_row.pack(fill="x", pady=(0, 5))', source)
        self.assertIn('action_row = tk.Frame(output_actions', source)
        self.assertIn('enumerate((6, 6, 4, 7))', source)
        self.assertIn('self.stop_button.grid(row=0, column=3, sticky="ew"', source)
        self.assertNotIn('text="复制选中内容"', source)
        self.assertIn('输出区：鼠标左键拖选后自动复制', source)
        self.assertIn('self.output_text.bind("<ButtonRelease-1>"', source)
        self.assertNotIn('self.output_text.bind("<Button-3>"', source)
        self.assertIn('self.output_text.bind("<Control-c>"', source)
        self.assertIn('self.input_text.bind("<Button-3>"', source)
