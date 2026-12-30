"""Real Tk view tests, including hidden-page delivery."""
import os
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import LocalAIStudio as studio


class TerminalView(unittest.TestCase):
    def setUp(self):
        app = self.app = object.__new__(studio.LocalAIStudio)
        try:
            tk.Tk.__init__(app)
        except tk.TclError as exc:
            if os.name != "nt" and not os.environ.get("DISPLAY"):
                self.skipTest(str(exc))
            raise
        self.addCleanup(app.destroy)
        app.geometry("720x420")
        app.output_text = tk.Text(app, wrap="word", state="disabled")
        app._init_screen()
        app.output_text.pack(fill="both", expand=True)
        app.task_status = Mock()
        app.current_task = None
        self.settle()

    def settle(self):
        self.app.after(100, self.app.quit)
        self.app.mainloop()

    def test_wrapped_long_line_selection_preserves_original(self):
        app = self.app
        expected = "前\n\n" + "中😀" * 50000 + "\n尾"
        for i in range(0, len(expected), 8192):
            app._append_output(expected[i:i+8192])
        self.assertEqual(app._rendered, 0)
        self.settle()
        self.assertTrue(app.output_text.tag_ranges("display-break"))
        self.assertEqual(app._selection_text(app.output_text, "1.0", "end-1c"), expected)
        self.assertEqual(app.output_text.cget("state"), "disabled")

    def test_hidden_page_and_clear_before_render(self):
        app = self.app
        app.output_text.pack_forget()
        app.update()
        app._append_output("x"*100002)
        self.assertIsNone(app._render_timer)
        self.assertEqual(app.output_text.get("1.0", "end-1c"), "")
        app.output_text.pack(fill="both", expand=True)
        self.settle()
        self.assertEqual(app._selection_text(app.output_text, "1.0", "end-1c"), "x"*100002)
        app._append_output("pending")
        app.clear_output()
        self.settle()
        self.assertEqual(app.output_text.get("1.0", "end-1c"), "")

    def test_manual_copy_wins_over_pending_selection(self):
        app = self.app
        app._append_output("选中部分\n全部内容")
        self.settle()
        app.output_text.tag_add("sel", "1.0", "1.2")
        with patch.object(studio, "set_system_clipboard_text") as clipboard:
            app._output_selection_released()
            app.copy_result()
            self.settle()
            clipboard.assert_called_once_with("选中部分\n全部内容")
            app._output_selection_released()
            self.settle()
            clipboard.assert_called_with("选中")
