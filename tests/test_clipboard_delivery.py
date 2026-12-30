"""Clipboard contract tests. Win32 calls here are simulated, not OS acceptance."""
import ctypes
import unittest
from unittest.mock import Mock, patch, call

import LocalAIStudio as studio


class ClipboardContract(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.user = self.api.user32
        self.kernel = self.api.kernel32
        self.user.GetActiveWindow.return_value = 0x100000123
        self.user.IsWindow.return_value = 1
        self.memory = ctypes.create_string_buffer(1024)
        self.kernel.GlobalAlloc.return_value = 42
        self.kernel.GlobalSize.return_value = len(self.memory)
        self.kernel.GlobalLock.return_value = ctypes.addressof(self.memory)
        self.user.GetClipboardData.return_value = 42
        for item in (patch.object(ctypes, "windll", self.api, create=True),
                     patch.object(studio.time, "sleep")):
            item.start()
            self.addCleanup(item.stop)

    def test_owner_write_and_reopen_retries_utf16(self):
        self.user.OpenClipboard.side_effect = [0, 1, 1, 0, 1, 1]
        self.user.SetClipboardData.side_effect = [0, 42]
        self.user.GetClipboardData.side_effect = [0, 42]
        studio.set_system_clipboard_text("中😀\n\n尾\r\n")
        self.assertEqual(self.user.OpenClipboard.call_args_list, [call(0x100000123)] * 6)
        self.assertEqual(self.user.CloseClipboard.call_count, 4)
        self.assertTrue(self.memory.raw.startswith("中😀\r\n\r\n尾\r\n\0".encode("utf-16le")))
        self.kernel.GlobalFree.assert_not_called()

    def test_mismatch_never_rewrites_external_copy(self):
        other = ctypes.create_string_buffer("other\0".encode("utf-16le"))
        self.kernel.GlobalLock.side_effect = [ctypes.addressof(self.memory), ctypes.addressof(other)]
        with self.assertRaisesRegex(OSError, "不一致"):
            studio.set_system_clipboard_text("test")
        self.user.SetClipboardData.assert_called_once()
        self.kernel.GlobalFree.assert_not_called()

    def test_busy_and_unreadable_clipboard(self):
        self.user.OpenClipboard.return_value = 0
        with self.assertRaises(OSError):
            studio.set_system_clipboard_text("正文")
        self.kernel.GlobalFree.assert_called_once_with(42)
        self.user.OpenClipboard.return_value = 1
        self.user.GetClipboardData.return_value = 0
        with self.assertRaisesRegex(OSError, "回读"):
            studio.set_system_clipboard_text("正文")
        self.kernel.GlobalFree.assert_called_once_with(42)

    def test_reject_invalid_owner_and_embedded_null_before_empty(self):
        self.user.IsWindow.return_value = 0
        with self.assertRaises(OSError):
            studio.set_system_clipboard_text("正文")
        with self.assertRaises(ValueError):
            studio.set_system_clipboard_text("a\0b")
        self.user.EmptyClipboard.assert_not_called()


class ResultButtons(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(studio.LocalAIStudio)
        self.app.task_status = Mock()
        self.app.output_text = Mock()
        self.app.output_text.winfo_viewable.return_value = False
        self.app._init_screen()
        self.app.current_task = None
        self.app.last_result = "正文😀\r\n\n[执行状态：failed；退出码：17；耗时：0.01s]"
        self.app.last_output_complete = True
        for name in ("set_system_clipboard_text", "messagebox"):
            item = patch.object(studio, name)
            setattr(self, name, item.start())
            self.addCleanup(item.stop)

    def test_only_completed_and_complete_including_command_failure(self):
        app = self.app
        app.current_task = {"id": "running"}
        app.copy_current_result()
        app.current_task = None
        app.last_output_complete = False
        app.copy_current_result()
        self.set_system_clipboard_text.assert_not_called()
        app.last_output_complete = True
        app.copy_current_result()
        self.set_system_clipboard_text.assert_called_once_with(app.last_result)
        notice = app.task_status.configure.call_args.kwargs["text"]
        self.assertIn("字符", notice)
        self.assertIn("3 行", notice)

    def test_clear_clip_and_copy_all_exact(self):
        app = self.app
        data = "\nPS> task1\n" + "中文😀"*90000 + "\n\nPS> task2\n尾"
        app._append_output(data[:150000])
        app._append_output(data[150000:])
        self.assertLess(len(app._screen), len(data))
        app.copy_result()
        self.set_system_clipboard_text.assert_called_once_with(data)
        app.clear_output()
        app._append_output("new")
        app.copy_result()
        self.set_system_clipboard_text.assert_called_with("new")

    def test_transcript_limit_refuses_partial_copy(self):
        app = self.app
        app._transcript_limit = 10
        app._append_output("x"*11)
        app.copy_result()
        self.set_system_clipboard_text.assert_not_called()
        self.messagebox.showerror.assert_called_once()
        app.clear_output()
        app._append_output("recovered")
        app.copy_result()
        self.set_system_clipboard_text.assert_called_once_with("recovered")

    def test_readback_failure_never_reports_success(self):
        self.set_system_clipboard_text.side_effect = OSError("回读失败")
        self.app.copy_current_result()
        self.messagebox.showerror.assert_called_once()
        self.assertIn("失败", self.app.task_status.configure.call_args.kwargs["text"])
