"""Explicit wide table pipelines must not change native/interactive commands."""
import unittest
from test_task_lifecycle import HOST, HostCase, receive


@unittest.skipUnless(HOST, "PowerShell required")
class WideTables(HostCase):
    def test_long_cjk_row_and_following_task(self):
        session, events = self.start()
        session.execute("table", '[pscustomobject]@{Path=("中"*100002)+"END"; Last="TAIL"} | Format-Table -AutoSize')
        text, done = receive(events, "table")
        self.assertEqual(done["exit_code"], 0)
        self.assertEqual(text.count("中"*100002 + "END"), 1)
        self.assertEqual(text.count("TAIL"), 1)
        self.next_command(session, events)

    def test_setup_table_and_tail_in_same_command(self):
        session, events = self.start()
        session.execute("table", """
$row = [pscustomobject]@{Path=("a"*6000)+"END"; Last="RIGHT"}
[Console]::WriteLine("lead")
$row | ft -AutoSize  # keep inline comments
[Console]::Write("tail")
""")
        text, done = receive(events, "table")
        self.assertEqual(done["exit_code"], 0)
        self.assertLess(text.index("lead"), text.index("a"*6000 + "END"))
        self.assertLess(text.index("RIGHT"), text.index("tail"))
        session.execute("check", '[Console]::Write($row.Last)')
        self.assertEqual(receive(events, "check")[0], "RIGHT")
