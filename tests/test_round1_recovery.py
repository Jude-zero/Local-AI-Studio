"""Targeted checks for the first round follow-up."""
import base64
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_task_lifecycle import HOST, HostCase, application, ps_string, receive, studio, pump


@unittest.skipUnless(HOST, "PowerShell required")
class RecoveryTests(HostCase):
    def test_delayed_launch_and_unowned_writer(self):
        session, events = self.start()
        # A's thread has not even started the native child when A completes.
        exe = sys.executable.replace("\\", "\\\\").replace("'", "''")
        session.execute("A", f"""
Add-Type -TypeDefinition 'using System;
using System.Threading;
using System.Diagnostics;
public class Late {{
    public static ManualResetEvent Go = new ManualResetEvent(false);
    public static ManualResetEvent Started = new ManualResetEvent(false);
    public static ManualResetEvent Done = new ManualResetEvent(false);
    public static string Status;
    public static void Begin() {{
        Thread t = new Thread(() => {{
            try {{
                Started.Set();
                if (!Go.WaitOne(15000)) return;
                var info = new ProcessStartInfo("{exe}", "-c \\"import os;os.write(1,b''A-out'');os.write(2,b''A-err'')\\"");
                info.UseShellExecute = false;
                using(var p = Process.Start(info)) {{ p.WaitForExit(); Status = p.ExitCode.ToString(); }}
                Console.WriteLine("A-managed");
            }} catch(Exception ex) {{ Status = ex.ToString(); }}
            finally {{ Done.Set(); }}
        }});
        t.IsBackground = true;
        t.Start();
        Started.WaitOne(5000);
    }}
    public static void Unknown() {{
        var ok = new ManualResetEvent(false);
        ThreadPool.UnsafeQueueUserWorkItem(_ => {{ Console.Write("unknown"); ok.Set(); }}, null);
        if(!ok.WaitOne(5000)) throw new Exception("worker failed");
    }}
}}'
[Late]::Begin()
[Console]::Write("A")
""")
        self.assertEqual(receive(events, "A")[0], "A")
        session.execute("B", """
[Console]::WriteLine("B-start")
[Late]::Go.Set() | Out-Null
[void][Late]::Done.WaitOne(10000)
[Console]::Write("B-end-" + [Late]::Status)
""")
        notices = []

        def result(tid):
            body = []
            while True:
                e = events.get(timeout=15)
                if e["type"] == "session":
                    notices.append(e["text"])
                    continue
                self.assertEqual(e["id"], tid)
                if e["type"] == "done":
                    self.assertEqual(e["exit_code"], 0)
                    return "".join(body)
                self.assertEqual(e["type"], "output")
                body.append(e["text"])

        self.assertEqual(result("B"), "B-start" + os.linesep + "B-end-0")
        self.assertEqual("".join(session.current_output), "B-start" + os.linesep + "B-end-0")
        session.execute("C", '[Late]::Unknown();[Console]::Write("C")')
        self.assertEqual(result("C"), "C")
        self.assertTrue(any("隔离" in msg for msg in notices))

    def test_old_stdin_eof_and_new_readhost(self):
        session, events = self.start()
        with tempfile.TemporaryDirectory() as path:
            reply = Path(path) / "reply"
            child = f"import os,pathlib;pathlib.Path({str(reply)!r}).write_bytes(os.read(0,256))"
            data = base64.b64encode(child.encode()).decode()
            session.execute("A", f"""
$info = [Diagnostics.ProcessStartInfo]::new({ps_string(sys.executable)})
$info.UseShellExecute = $false
$info.Arguments = '-c "import base64;exec(base64.b64decode(''{data}''))"'
$child = [Diagnostics.Process]::Start($info)
[Console]::Write("A")
""")
            self.assertEqual(receive(events, "A")[0], "A")
            session.execute("B", '$r=Read-Host "B"; [void]$child.WaitForExit(3000);[Console]::Write($r)')
            self.assertEqual(events.get(timeout=10)["type"], "prompt")
            session.send_input("新输入")
            self.assertEqual(receive(events, "B")[0], "新输入")
            self.assertEqual(reply.read_bytes(), b"")

    def test_missing_both_markers(self):
        script = "\n".join(line for line in studio.BOOTSTRAP_PS.splitlines()
                           if not any(x in line for x in ("WriteLine('__LOCALAI_DONE__|",
                                                          "WriteLine('__LOCALAI_RETURN__|")))
        with patch.object(studio, "BOOTSTRAP_PS", script):
            session, events = self.start()
        session.boundary_timeout = .35
        session.execute("A", '[Console]::Write("A")')
        text, failure = receive(events, "A", "capture_failed")
        self.assertEqual(text, "A")
        self.assertIn("DONE", failure["text"])
        self.next_command(session, events)

    def test_slow_callback_is_not_a_lost_done(self):
        session, events = self.start()
        session.boundary_timeout = .3

        def slow(event):
            if event["type"] == "output":
                time.sleep(.8)
            events.put(event)

        session.callback = slow
        session.execute("A", '[Console]::WriteLine("OK")')
        self.assertEqual(receive(events, "A")[0], "OK" + os.linesep)
        self.assertTrue(session.alive)

    def test_reset_reentry_reuses_single_host(self):
        session, events = self.start()
        hosts = []

        def submit(event):
            events.put(event)
            if event["type"] == "reset":
                session.execute("B", '[Console]::Write("B")')
                hosts.append(session.proc)

        session.callback = submit
        session.execute("A", "Start-Sleep 60")
        with patch.object(session, "start", wraps=session.start) as start:
            self.assertTrue(session.stop_and_restart("A"))
            self.assertEqual(start.call_count, 1)
        self.assertIs(session.proc, hosts[0])
        self.assertEqual(receive(events, "A", "reset")[1]["id"], "A")
        self.assertEqual(receive(events, "B")[0], "B")

    def test_reader_limit_releases_after_child_exit(self):
        session, events = self.start()
        session.max_readers = 1
        session.execute("A", f"""
$info = [Diagnostics.ProcessStartInfo]::new({ps_string(sys.executable)})
$info.UseShellExecute = $false
$info.Arguments = '-c "import time;time.sleep(1.5)"'
$child = [Diagnostics.Process]::Start($info)
[Console]::Write("A")
""")
        reader = next(iter(session._readers))
        self.assertEqual(receive(events, "A")[0], "A")
        with self.assertRaisesRegex(RuntimeError, "管道"):
            session.execute("B", '"busy"')
        reader.join(5)
        self.assertFalse(reader.is_alive())
        self.next_command(session, events)

    def test_failed_tree_cleanup_is_reported(self):
        session, events = self.start()
        session.execute("A", "Start-Sleep 60")
        with patch.object(session, "_terminate_process_tree", side_effect=OSError("tree failure")):
            self.assertFalse(session.stop_and_restart("A"))
        self.assertIn("tree failure", receive(events, "A", "capture_failed")[1]["text"])
        self.next_command(session, events)

    def test_real_tk_recovery(self):
        import tkinter as tk
        app = application()
        try:
            tk.Tk.__init__(app)
        except tk.TclError as exc:
            if os.name != "nt" and not os.environ.get("DISPLAY"):
                self.skipTest(str(exc))
            raise
        app.withdraw()
        self.addCleanup(app.destroy)
        del app.after
        main = threading.get_ident()
        threads = []
        app._append_output.side_effect = lambda text: threads.append(threading.get_ident())
        app.normal_session, _ = self.start(app._session_callback("normal"))
        app.after(1, app._drain_ui)
        results = []

        def launch(code):
            app.input_text.get.return_value = code
            app.run_command()
            app.after(20, check)

        def check():
            if app.current_task:
                app.after(20, check)
                return
            results.append((app.last_output_complete, app.last_result))
            if len(results) == 1:
                launch('[Console]::Write("恢复-😀")')
            else:
                app.quit()

        app.after(1, launch, "[Environment]::Exit(23)")
        app.after(20000, app.quit)
        try:
            app.mainloop()
        finally:
            # Break the mutually recursive test callbacks on Tk's thread.
            # Otherwise a later reader's cyclic GC can release this interpreter.
            del launch, check
        self.assertEqual([ok for ok, _ in results], [False, True], results)
        self.assertTrue(results[1][1].startswith("恢复-😀"))
        self.assertEqual(set(threads), {main})
        self.assertEqual(app._save_report.call_count, 2)


class GenerationTests(unittest.TestCase):
    def test_reused_id_rejects_old_generation(self):
        app = application()
        app.current_task = dict(id="same", session="normal", generation="new")
        post = app._session_callback("normal")
        for kind in ("output", "prompt", "done", "reset", "capture_failed"):
            post(dict(type=kind, id="same", generation="old", exit_code=0, text="A"))
        post(dict(type="output", id="same", generation="new", text="B"))
        pump(app, app.pending.empty)
        self.assertEqual(app.current_output, ["B"])
        app._save_report.assert_not_called()
