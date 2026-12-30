"""Replay the wire protocol everywhere. Exercise the real Windows host on Windows."""
import base64
import hashlib
import json
import os
import queue
import shutil
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import LocalAIStudio as studio


TOKENS = studio.protocol_tokens("0123456789abcdef01234567")
DONE = TOKENS["done"] + "task|0\r\n"
LONG = "BEGIN-" + "中" * 99992 + "-END"


def output(events):
    return "".join(event["text"] for event in events if event["type"] == "output")


def check_long(case, actual):
    case.assertEqual(len(LONG), 100002)
    case.assertEqual(len(actual), len(LONG))
    case.assertTrue(actual.startswith("BEGIN-") and actual.endswith("-END"))
    case.assertEqual(hashlib.sha256(actual.encode()).hexdigest(), hashlib.sha256(LONG.encode()).hexdigest())
    case.assertEqual(actual, LONG)


class CaptureTests(unittest.TestCase):
    def replay(self, wire, size=16384):
        events = []
        parser = studio._OutputParser(TOKENS, events.append)
        data = wire.encode() if isinstance(wire, str) else wire
        for offset in range(0, len(data), size):
            parser.feed(data[offset:offset + size])
        parser.feed(b"", final=True)
        return events

    def capture(self, text, size=16384):
        events = self.replay(text + DONE, size)
        self.assertEqual(events[-1], {"type": "done", "id": "task", "exit_code": 0})
        self.assertTrue(all(e["type"] == "output" for e in events[:-1]))
        return output(events)

    def test_utf8_empty_lines_indentation_and_terminators(self):
        for text in ("", "\n", "\r\n\r\n", "\n\n中文 English 😀\r\n\r\n\t  x  \n\n",
                     "   \t\t\rabc", "末行无换行", "x\n", "x\r\n"):
            with self.subTest(text=text):
                self.assertEqual(self.capture(text, 1), text)

    def test_long_single_line(self):
        for size in (73, 4096, 16384, 400000):
            with self.subTest(size=size):
                check_long(self, self.capture(LONG, size))

    def test_many_lines(self):
        text = "".join(f"{n:05d}\t行😀\r\n" for n in range(12000))
        self.assertEqual(self.capture(text, 1021), text)

    def test_invalid_bytes_and_incomplete_utf8_are_visible(self):
        self.assertEqual(output(self.replay(b"a\xffb\xf0\x9f", 1)), r"a\xffb\xf0\x9f")

    def test_clixml_strings_and_repeated_messages(self):
        xml = ('#< CLIXML\r\n<Objs xmlns="http://schemas.microsoft.com/powershell/2004/04">\r\n'
               '<S S="Error">中文_x000D__x000A_</S>'
               '<Obj><S N="Message">重复</S></Obj><Obj><S N="Message">重复</S></Obj>'
               '</Objs>\n')
        self.assertEqual(self.capture(xml + "尾\n", 7), "中文\r\n重复\n重复\n尾\n")

    def test_broken_xml_recovery_and_next_command(self):
        for broken in ("#< CLIXML\n<Objs>正文</Objs>\n", "#< CLIXML\n<Objs><Unknown/></Objs>\n",
                       "#< CLIXML\n<Objs>bad\n正文\n", "#< CLIXML\n<Objs><S></Objs>\n",
                       "#< CLIXML\n正文\n", "#< CLIXML\n<Objs>未结束"):
            with self.subTest(broken=broken):
                events = self.replay(broken + DONE + "下一条" + DONE.replace("task", "next"), 5)
                self.assertEqual(output(events), broken + "下一条")
                self.assertEqual([e["id"] for e in events if e["type"] == "done"], ["task", "next"])

    def test_oversize_xml_preserved_with_done(self):
        xml = "#< CLIXML\n<Objs>\n" + "x" * 256 + "\n</Objs>\n"
        with patch.object(studio._OutputParser, "_xml_limit", 128):
            self.assertEqual(self.capture(xml, 37), xml)

    def test_batch_limit_and_prompt_flush_without_line_break(self):
        events = []
        parser = studio._OutputParser(TOKENS, events.append)
        for _ in range(32):
            parser.feed(b"x" * 4096)
        self.assertEqual(len(events), 1)
        self.assertEqual(output(events), "x" * 131072)
        parser.feed(b"y" * 8192 + b"[Y/")
        parser.feed(b"N]")
        self.assertEqual(events[-1]["mode"], "native")
        self.assertEqual(output(events), "x" * 131072 + "y" * 8192 + "[Y/N]")
        parser.feed(DONE.encode())
        self.assertEqual(events[-1]["type"], "done")

    def test_admin_transport_preserves_fragment_boundaries(self):
        # Exercise the real JSON socket reader, without claiming UAC coverage.
        events = queue.Queue()
        client_socket, sender = socket.socketpair()
        client = studio.AdminSessionClient(client_socket, events.put)
        try:
            expected = self.replay(LONG + "\r\n\r\n尾" + DONE, 4096)
            for event in expected:
                payload = json.dumps(dict(type="event", event=event), ensure_ascii=False)
                sender.sendall((payload + "\n").encode())
            received = [events.get(timeout=3) for _ in expected]
            self.assertEqual(received, expected)
            self.assertEqual(output(received), LONG + "\r\n\r\n尾")
        finally:
            sender.close()
            client.close()
            client.file.close()

    def test_adjacent_error_and_done(self):
        error = base64.b64encode("失败\n位置".encode()).decode()
        text = "开始" + TOKENS["error"] + error + "\r\n结束"
        self.assertEqual(self.capture(text, 3), "开始[错误] 失败\n位置\n结束")

    def test_protocol_and_prompt_order(self):
        prompt = base64.b64encode("密码".encode()).decode()
        events = self.replay(TOKENS["ready"] + "\n甲" + TOKENS["prompt"] + prompt + "|1\n乙" + DONE, 1)
        self.assertEqual([e["type"] for e in events], ["ready", "output", "prompt", "output", "done"])
        self.assertEqual(events[2], dict(type="prompt", prompt="密码", secure=True, mode="readhost"))
        self.assertEqual(output(events), "甲乙")

    def test_native_prompt_before_newline(self):
        events = []
        parser = studio._OutputParser(TOKENS, events.append)
        parser.feed(b"confirm [Y/")
        parser.feed(b"N]")
        self.assertEqual(events[-1]["mode"], "native")
        parser.feed((" ok\r\n" + DONE).encode())
        self.assertEqual(output(events), "confirm [Y/N] ok\r\n")
        self.assertEqual(sum(e["type"] == "prompt" for e in events), 1)

    def test_ui_and_report_consume_exact_fragments(self):
        app = object.__new__(studio.LocalAIStudio)
        app.current_task = {"session": "normal", "id": "task", "started_perf": time.perf_counter()}
        app.current_output = []
        for name in ("_append_output", "_save_report", "prompt_frame", "input_text", "run_button",
                     "paste_button", "clear_input_button", "task_status"):
            setattr(app, name, Mock())
        body = "\r\n" + LONG + "\n\n末行"
        for event in self.replay(body + DONE, 4096):
            app._handle_session_event("normal", event)
        self.assertEqual(app._save_report.call_args.args[0]["output"], body)
        self.assertTrue(app.last_result.startswith(body + "\n\n[执行状态"))
        screen = "".join(c.args[0] for c in app._append_output.call_args_list[:-1])
        self.assertEqual(screen, body.replace("\r\n", "\n"))


HOST = studio.ps_executable() if os.name == "nt" else shutil.which("pwsh")


@unittest.skipUnless(HOST, "Install pwsh to run optional Linux PowerShell integration tests")
class HostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = queue.Queue()
        if os.name == 'nt':
            diag = r"""
    [DllImport("kernel32.dll")] static extern SafeFileHandle OpenThread(uint rights,bool inherit,int id);
    [DllImport("ntdll.dll")] static extern int NtQueryInformationThread(SafeFileHandle t,int c,out IntPtr p,int size,IntPtr n);
    static string details = "";
    static int seq, drainId;
    static void Trace() {
        seq++;
        if (seq==1) details += "drain=" + drainId;
        if (seq==13) {
            using(var go=new System.Threading.ManualResetEvent(false)){
                System.Threading.ThreadPool.UnsafeQueueUserWorkItem(_=> { details+=" worker="+GetCurrentThreadId(); go.Set(); },null);
                go.WaitOne();
            }
        }
        details += " #" + seq + " pool=" + PoolBusy() + " retired=" + retired;
        using (var proc = System.Diagnostics.Process.GetCurrentProcess()) {
            foreach (System.Diagnostics.ProcessThread t in proc.Threads) {
                if (seq>1 && seq!=13 && hostThreads.Contains(t.Id)) continue;
                using (var h = OpenThread(64,false,t.Id)) {
                    IntPtr p;
                    if (NtQueryInformationThread(h,9,out p,IntPtr.Size,IntPtr.Zero)!=0) continue;
                    foreach (System.Diagnostics.ProcessModule m in proc.Modules) {
                        long d=p.ToInt64()-m.BaseAddress.ToInt64();
                        if (d>=0 && d<m.ModuleMemorySize) details += " " + t.Id + "/" + m.ModuleName + "+" + d.ToString("X") + "/" + t.ThreadState;
                    }
                }
            }
        }
    }
"""
            script = studio.BOOTSTRAP_PS.replace("static int retired,", diag + "static int retired,").replace(
                "byte[] buffer = new byte[8192]", "drainId=GetCurrentThreadId(); byte[] buffer = new byte[8192]").replace(
                "uncertain = HasExtraThreads", "Trace(); uncertain = HasExtraThreads").replace(
                'Idle("已隔离', 'Idle(details + "已隔离')
            script = script.replace('public static void Idle', 'public static string TraceLog() {return details;} public static void Idle')
            patcher = patch.object(studio, 'BOOTSTRAP_PS', script)
            patcher.start()
            cls.addClassCleanup(patcher.stop)
        # Never substitute PowerShell Core for Windows PowerShell on Windows.
        with patch.object(studio, "ps_executable", return_value=HOST):
            cls.session = studio.PowerShellSession(cls.events.put)
        cls.addClassCleanup(cls.shutdown)
        event = cls.events.get(timeout=20)
        if event["type"] != "ready":
            raise AssertionError(event)

    @classmethod
    def shutdown(cls):
        session = cls.session
        session.close()
        if session.reader_thread:
            session.reader_thread.join(timeout=5)
        if session.proc:
            session.proc.wait(timeout=5)
            session.proc.stdout.close()
            session.proc.stdin.close()

    def execute(self, code, rc=0, prompt=None):
        task_id = os.urandom(6).hex()
        self.session.execute(task_id, code)
        events = []
        while True:
            event = self.events.get(timeout=15)
            if event["type"] == "done":
                self.assertEqual(event, dict(type="done", id=task_id, exit_code=rc), output(events)[:300])
                self.assertIsNone(prompt, "Expected an interactive prompt")
                self.assertEqual(output(events), "".join(self.session.current_output))
                return output(events)
            if event["type"] == "prompt":
                self.assertIsNotNone(prompt)
                mode, secure, value = prompt
                self.assertEqual((event["mode"], event["secure"]), (mode, secure))
                self.session.send_input(value, mode)
                prompt = None
            else:
                self.assertEqual(event["type"], "output", event)
                events.append(event)

    def test_objects_and_consecutive_commands(self):
        text = self.execute('[pscustomobject]@{Name="中文项目"; Number=753}')
        self.assertIn("中文项目", text)
        self.assertIn("753", text)
        self.assertEqual(self.execute('[Console]::Out.Write("next")'), "next")

    def test_auto_size_table_complete_before_done(self):
        text = self.execute('1..20 | ForEach-Object { [pscustomobject]@{Name=("row-{0:D2}" -f $_); Id=$_} } | Format-Table -AutoSize')
        self.assertIn("Name", text)
        self.assertIn("Id", text)
        self.assertEqual([line.split()[0] for line in text.splitlines() if "row-" in line],
                         [f"row-{n:02d}" for n in range(1, 21)])
        self.assertEqual(self.execute('[Console]::Write("end")'), "end")

    def test_wide_table_keeps_rightmost_column(self):
        text = self.execute('1..3 | ForEach-Object { [pscustomobject]@{Path=("中"*120); End="TAIL-$_"} } | Format-Table -AutoSize')
        self.assertEqual(text.count("中" * 120), 3)
        for n in range(1, 4):
            self.assertIn(f"TAIL-{n}", text)

    def test_object_precedes_terminating_error(self):
        text = self.execute('[pscustomobject]@{Name="OBJECT"; Id=42}; throw "EXCEPTION"', 1)
        self.assertLess(text.index("OBJECT"), text.index("EXCEPTION"))

    def test_raw_and_formatted_long_output(self):
        check_long(self, self.execute('[Console]::Write("BEGIN-" + ("中"*99992) + "-END")'))
        text = self.execute('"BEGIN-" + ("中"*99992) + "-END"')
        self.assertTrue(text.endswith(os.linesep))
        check_long(self, text.removesuffix(os.linesep))

    def test_many_ordered_lines_from_powershell(self):
        text = self.execute('1..12000 | ForEach-Object { "行-$_" }')
        self.assertEqual(text, "".join(f"行-{n}{os.linesep}" for n in range(1, 12001)))

    def test_multiline_and_unicode(self):
        self.assertEqual(self.execute('""; "中😀"; ""; "  English`t"; ""'),
                         os.linesep.join(["", "中😀", "", "  English\t", "", ""]))

    def test_interleaved_errors_and_recovery(self):
        text = self.execute('"FIRST"; Write-Error "错误-甲"; "SECOND"; Write-Error "错误-乙"; "LAST"', 1)
        offsets = [text.index(word) for word in ("FIRST", "错误-甲", "SECOND", "错误-乙", "LAST")]
        self.assertEqual(offsets, sorted(offsets), text[:2200])
        self.assertNotIn("$global:LASTEXITCODE", text)
        self.assertIn("异常", self.execute('throw "异常"', 1))
        self.assertEqual(self.execute('[Console]::Write("recovered")'), "recovered")

    def test_error_fallback_and_repeated_messages(self):
        text = self.execute('Write-Error "silent-data" -ErrorAction SilentlyContinue', 1)
        self.assertIn("silent-data", text)
        text = self.execute('Write-Error "repeat-me"; Write-Error "repeat-me"', 1)
        self.assertEqual(text.count("repeat-me"), 2)
        self.assertNotIn("silent-data", text)

    def test_direct_stderr_no_newlines(self):
        text = self.execute('[Console]::Out.Write("甲"); [Console]::Error.Write("乙"); [Console]::Out.Write("丙")')
        self.assertEqual(text, "甲乙丙")

    def test_native_exit_code(self):
        self.execute("cmd.exe /d /c exit 17" if os.name == "nt" else "/bin/sh -c 'exit 17'", 17)
        self.assertEqual(self.execute('[Console]::Write("ok")'), "ok")

    def test_persistent_state(self):
        with tempfile.TemporaryDirectory() as folder:
            # Windows TEMP may contain an 8.3 alias; Get-Location expands it.
            folder = str(Path(folder).resolve(strict=True))
            escaped = folder.replace("'", "''")
            self.execute(f"$lasVar=753; function Get-LasValue {{ $lasVar }}; Push-Location -LiteralPath '{escaped}'")
            try:
                text = self.execute('[Console]::Write("$(Get-LasValue)|$((Get-Location).Path)")')
                self.assertEqual(text, "753|" + folder)
            finally:
                self.execute("Pop-Location")

    def test_read_host(self):
        self.assertEqual(self.execute('[Console]::Write("前"); $a=Read-Host "问题"; [Console]::Write($a)',
                                      prompt=("readhost", False, "中文😀")), "前中文😀")
        self.assertEqual(self.execute('$a=Read-Host "问题" -AsSecureString; if ($a -isnot [Security.SecureString]) { throw "wrong type" }; [Console]::Write($a.Length)',
                                      prompt=("readhost", True, "abc")), "3")

    def test_native_prompt(self):
        if os.name == "nt":
            print(self.execute('[Console]::Write([LocalAIOutput]::TraceLog())'), flush=True)
        exe = sys.executable.replace("'", "''")
        command = f"""& '{exe}' -u -c 'print(input(chr(91)+chr(89)+chr(47)+chr(78)+chr(93)),end=str())'"""
        self.assertEqual(self.execute(command, prompt=("native", False, "y")), "[Y/N]y")
