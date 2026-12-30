"""Round 2: preserve payloads across CLIXML, error and command boundaries."""
import unittest

from test_output_capture import TOKENS, DONE, studio, output
from test_task_lifecycle import HostCase, HOST, receive


class ProtocolRecovery(unittest.TestCase):
    def replay(self, text):
        events = []
        parser = studio._OutputParser(TOKENS, events.append)
        for byte in (text + DONE).encode():
            parser.feed(bytes([byte]))
        parser.feed(b"", final=True)
        self.assertEqual([e["type"] for e in events if e["type"] != "output"], ["done"])
        self.assertEqual(events[-1]["id"], "task")
        return output(events)

    def test_xml_utf16_escapes_and_adjacent_tail(self):
        xml = "#< CLIXML\r\n<Objs><S>_x4E2D__xD83D__xDE00__x005F_x000A_</S></Objs>"
        self.assertEqual(self.replay(xml + "尾😀"), "中😀_x000A_\n尾😀")

    def test_second_envelope_after_broken_one(self):
        damaged = "#< CLIXML\n<Objs><S>原始错误\n"
        valid = '#< CLIXML\n<Objs><S S="Error">错误[Y/N]</S></Objs>\n'
        self.assertEqual(self.replay(damaged + valid + "尾"), damaged + "错误[Y/N]\n尾")

    def test_broken_error_never_hides_done(self):
        self.assertEqual(self.replay("头" + TOKENS["error"] + "bad!"), "头bad!")


@unittest.skipUnless(HOST, "PowerShell required")
class ErrorFallback(HostCase):
    def test_same_stdout_and_silent_error_before_throw(self):
        session, events = self.start()
        session.execute("A", '"相同"; Write-Error "相同" -ErrorAction SilentlyContinue; throw "最后"')
        text, done = receive(events, "A")
        self.assertEqual(done["exit_code"], 1)
        self.assertTrue(text.startswith("相同"))
        self.assertEqual(text.count("[错误] 相同"), 1)
        self.assertEqual(text.count("[错误] 最后"), 1)
        self.assertLess(text.index("[错误] 相同"), text.index("[错误] 最后"))
        self.next_command(session, events)
