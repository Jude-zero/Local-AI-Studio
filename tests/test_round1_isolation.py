"""Real A/B interleavings for the three follow-up isolation defects."""
import os
import sys
import unittest

from test_task_lifecycle import HOST, HostCase, application, ps_string, pump, receive, submit


# The fixture keeps A alive until B releases it. All waits have test-only bounds.
WORKER = r"""
Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Threading;
public static class OldWork {
    public static ManualResetEvent Ready = new ManualResetEvent(false);
    public static ManualResetEvent Go = new ManualResetEvent(false);
    public static ManualResetEvent End = new ManualResetEvent(false);
    public static string Result = "not finished";
    public static void Start(string mode, string exe) {
        ThreadStart body = () => {
            Ready.Set();
            try {
                if (!Go.WaitOne(12000)) { Result = "timeout"; return; }
                if (mode == "pool" || mode == "standalone") {
                    var info = new ProcessStartInfo(exe,
                        "-c \"import os;os.write(1,b'A-out');os.write(2,b'A-err')\"");
                    info.UseShellExecute = false;
                    using (var p = Process.Start(info)) {
                        p.WaitForExit();
                        Result = p.ExitCode.ToString();
                    }
                } else if (mode == "read") {
                    Result = Console.ReadLine() == null ? "EOF" : "stole reply";
                } else if (mode == "raw") {
                    using (var reader = new System.IO.StreamReader(Console.OpenStandardInput()))
                        Result = reader.ReadLine() == null ? "EOF" : "stole reply";
                } else Result = "released";
            } catch (Exception ex) { Result = ex.GetType().Name; }
            finally { End.Set(); }
        };
        if (mode == "pool") ThreadPool.UnsafeQueueUserWorkItem(_ => body(), null);
        else if (mode == "standalone" || mode == "raw") {
            using (ExecutionContext.SuppressFlow()) {
                new Thread(body) { IsBackground = true }.Start();
            }
        } else new Thread(body) { IsBackground = true }.Start();
        if (!Ready.WaitOne(5000)) throw new Exception("A failed to start");
    }
}
'@
"""
RELEASE = """
[void][OldWork]::Go.Set()
if (-not [OldWork]::End.WaitOne(5000)) { throw "A did not finish" }
"""


@unittest.skipUnless(HOST, "PowerShell required")
class IsolationTests(HostCase):
    def worker(self, mode):
        return (WORKER + f"[OldWork]::Start('{mode}', {ps_string(sys.executable)})\n"
                '$keep = "kept"; [Console]::Write("A")')

    def start_app(self, mode):
        app = application()
        app.normal_session, _ = self.start(app._session_callback("normal"))
        self.assertEqual(self.run_ui(app, self.worker(mode))["output"], "A")
        return app

    def run_ui(self, app, code):
        submit(app, code)
        pump(app, lambda: app.current_task is None)
        return app._save_report.call_args.args[0]

    def assert_incomplete(self, app, report):
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["status"], "capture_failed")
        self.assertIn("未完整交付", report["output"])
        self.assertFalse(app.last_output_complete)
        self.assertNotIn("success", app.last_result)

    def test_old_managed_reader_cannot_take_new_reply(self):
        self.check_read("read")

    def test_unflowed_raw_reader_cannot_take_new_reply(self):
        self.check_read("raw")

    def check_read(self, mode):
        session, events = self.start()
        session.execute("A", self.worker(mode))
        self.assertEqual(receive(events, "A")[0], "A")
        session.execute("B", RELEASE + """
$reply = Read-Host "B"
[Console]::Write([OldWork]::Result + "|" + $reply + "|" + $keep)
""")
        self.assertEqual(events.get(timeout=10)["type"], "prompt")
        session.send_input("B-test-only")
        body, done = receive(events, "B")
        self.assertEqual(body, "EOF|B-test-only|kept")
        self.assertEqual(done["exit_code"], 0)
        self.next_command(session, events)

    def test_unflowed_worker_launches_child_during_b(self):
        self.check_late_launch("pool")

    def test_unflowed_standalone_launches_child_during_b(self):
        self.check_late_launch("standalone")

    def check_late_launch(self, mode):
        app = self.start_app(mode)
        pid = app.normal_session.proc.pid
        report = self.run_ui(app, '[Console]::Write("B-start|")\n' + RELEASE +
                             '[Console]::Write([OldWork]::Result + "|B-end")')
        self.assertEqual("".join(app.current_output), "B-start|0|B-end")
        self.assertEqual("".join(app.normal_session.current_output), "B-start|0|B-end")
        for marker in ("A-out", "A-err"):
            self.assertNotIn(marker, app.last_result)
            self.assertNotIn(marker, report["output"])
        self.assert_incomplete(app, report)
        self.assertEqual(self.run_ui(app, '[Console]::Write($keep)')["output"], "kept")
        self.assertEqual(app.normal_session.proc.pid, pid)

    def test_quarantined_foreground_native_result_cannot_claim_success(self):
        app = self.start_app("hold")
        native = f"""& {ps_string(sys.executable)} -c 'import sys;print(sys.argv[1])' B-native"""
        report = self.run_ui(app, '[Console]::WriteLine("B-start")\n' + native + RELEASE +
                             '[Console]::Write([OldWork]::Result + "|B-end")')
        self.assertEqual("".join(app.current_output), "B-start" + os.linesep + "released|B-end")
        self.assert_incomplete(app, report)
        recovered = self.run_ui(app, native)
        self.assertEqual(recovered["output"], "B-native" + os.linesep)
        self.assertEqual(recovered["status"], "success")
        self.assertTrue(app.last_output_complete)
