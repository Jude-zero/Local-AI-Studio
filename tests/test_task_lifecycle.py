"""Round 1: task-owned pipes, cancellation and failed-delivery recovery."""
import base64
import json
import os
from pathlib import Path
import queue
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import LocalAIStudio as studio


HOST = studio.ps_executable() if os.name == "nt" else shutil.which("pwsh")
TERMINAL = {"done", "reset", "capture_failed"}


def ps_string(s):
    return "'" + str(s).replace("'", "''") + "'"


def receive(events, task_id, terminal="done"):
    text = []
    while True:
        event = events.get(timeout=20)
        if event["type"] == "ready":
            continue
        if event.get("id") != task_id:
            raise AssertionError(f"Wrong owner for {task_id}: {event!r}")
        if event["type"] == terminal:
            return "".join(text), event
        if event["type"] != "output":
            raise AssertionError(event)
        text.append(event["text"])


def stop(session):
    session.close()
    if session.reader_thread:
        session.reader_thread.join(5)
    if session.proc:
        session.proc.wait(timeout=5)
        session.proc.stdin.close()
        session.proc.stdout.close()


class HostCase(unittest.TestCase):
    def setUp(self):
        host = patch.object(studio, "ps_executable", return_value=HOST)
        host.start()
        self.addCleanup(host.stop)

    def start(self, callback=None):
        events = queue.Queue()
        session = studio.PowerShellSession(callback or events.put)
        self.addCleanup(stop, session)
        if callback is None:
            self.assertEqual(events.get(timeout=20)["type"], "ready")
        return session, events

    def next_command(self, session, events):
        session.execute("next", '[Console]::Write("新任务")')
        self.assertEqual(receive(events, "next"), ("新任务", dict(type="done", id="next", exit_code=0)))
        self.assertIsNone(session.current_id)


@unittest.skipUnless(HOST, "PowerShell required")
class PipeTests(HostCase):
    def delayed_child(self, fds):
        # Handshake, not a timing guess: A's child cannot write until B signals.
        session, events = self.start()
        with tempfile.TemporaryDirectory() as directory:
            go = Path(directory) / "go"
            ack = Path(directory) / "ack"
            child = f"""
from pathlib import Path
import os, time
limit = time.monotonic() + 15
while not Path({str(go)!r}).exists():
    if time.monotonic() > limit: raise TimeoutError()
    time.sleep(.01)
for fd in {fds!r}:
    os.write(fd, ('LATE-A-' + str(fd) + '中文').encode())
Path({str(ack)!r}).touch()
"""
            encoded = base64.b64encode(child.encode()).decode()
            command = f"""
$lasPersistent = "保留"
$info = [Diagnostics.ProcessStartInfo]::new({ps_string(sys.executable)})
$info.UseShellExecute = $false
$info.Arguments = '-c "import base64;exec(base64.b64decode(''{encoded}''))"'
$child = [Diagnostics.Process]::Start($info)
[Console]::Write("A甲")
"""
            session.execute("A", command)
            task = session.channel
            self.assertEqual(receive(events, "A"), ("A甲", dict(type="done", id="A", exit_code=0)))
            self.assertTrue(task.reader.is_alive(), "The child must still own the inherited pipe")
            session.execute("B", f'''
[Console]::Write("B始")
[IO.File]::WriteAllText({ps_string(go)}, "go")
if (-not $child.WaitForExit(10000)) {{ throw "child blocked" }}
if ($child.ExitCode -ne 0) {{ throw "child failed" }}
[Console]::Write($lasPersistent + "B尾")
''')
            body, done = receive(events, "B")
            self.assertTrue(ack.exists())
            self.assertEqual(done["exit_code"], 0, body)
            self.assertEqual(body, "B始保留B尾")
            self.assertEqual("".join(session.current_output), body)
            task.reader.join(3)
            self.assertFalse(task.reader.is_alive())
            self.next_command(session, events)

    def test_late_stdout(self):
        self.delayed_child([1])

    def test_late_stderr(self):
        self.delayed_child([2])

    def test_child_writing_both_during_b(self):
        self.delayed_child([1, 2] * 2000)

    def test_one_hundred_exact_tasks(self):
        session, events = self.start()
        pid = session.proc.pid
        for i in range(100):
            body = f"任务-{i}\n\n😀-{i}"
            session.execute(str(i), f'[Console]::Write("任务-{i}`n`n😀-{i}")')
            self.assertEqual(receive(events, str(i)), (body, dict(type="done", id=str(i), exit_code=0)))
            self.assertEqual(session.proc.pid, pid)

    def test_cancel_during_auto_size_restart_immediately(self):
        session, events = self.start()
        proc = session.proc
        session.execute("A", '''
1..200 | ForEach-Object {
    if ($_ -eq 2) { [Console]::Error.WriteLine("FORMATTING"); Start-Sleep -Seconds 60 }
    [PSCustomObject]@{Name="row-$_"}
} | Format-Table -AutoSize
''')
        while True:
            event = events.get(timeout=10)
            self.assertEqual(event["type"], "output", event)
            if "FORMATTING" in event["text"]:
                break
        self.assertTrue(session.stop_and_restart("A"))
        self.assertIsNone(session.current_id)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(receive(events, "A", "reset")[1]["id"], "A")
        self.next_command(session, events)
        self.assertFalse(session.stop_and_restart("A"))
        self.assertTrue(events.empty())

    def test_unexpected_exit_then_restart(self):
        session, events = self.start()
        session.execute("A", "[Environment]::Exit(23)")
        _, failure = receive(events, "A", "capture_failed")
        self.assertTrue(failure["text"])
        self.next_command(session, events)

    def test_lost_done_with_return(self):
        with patch.object(studio, "BOOTSTRAP_PS", studio.BOOTSTRAP_PS.replace(
                "[Console]::Out.WriteLine('__LOCALAI_DONE__|' + $__LOCALAI_TaskId + '|' + $__LOCALAI_ExitCode)", "")):
            session, events = self.start()
        session.execute("A", '"first"')
        body, failure = receive(events, "A", "capture_failed")
        self.assertEqual(body, "first" + os.linesep)
        self.assertIn("DONE", failure["text"])
        self.next_command(session, events)

    def test_lost_return_does_not_limit_silent_command(self):
        with patch.object(studio, "BOOTSTRAP_PS", studio.BOOTSTRAP_PS.replace(
                "[Console]::Out.WriteLine('__LOCALAI_RETURN__|' + $__LOCALAI_TaskId)", "")):
            session, events = self.start()
        session.boundary_timeout = .3
        session.execute("A", 'Start-Sleep -Milliseconds 700; "after"')
        body, failure = receive(events, "A", "capture_failed")
        self.assertEqual(body, "after" + os.linesep)
        self.assertIn("RETURN", failure["text"])
        self.next_command(session, events)

    def test_missing_done_while_background_writer_holds_pipe(self):
        # Keep the pipe open after RETURN. EOF cannot rescue a lost DONE here.
        marker = "[Console]::Out.WriteLine('__LOCALAI_DONE__|' + $__LOCALAI_TaskId + '|' + $__LOCALAI_ExitCode)"
        script = studio.BOOTSTRAP_PS.replace(marker, "")
        with patch.object(studio, "BOOTSTRAP_PS", script):
            session, events = self.start()
        session.boundary_timeout = .4
        session.execute("A", f"""
$info = [Diagnostics.ProcessStartInfo]::new({ps_string(sys.executable)})
$info.UseShellExecute = $false
$info.Arguments = '-c "import time;time.sleep(3)"'
$child = [Diagnostics.Process]::Start($info)
"foreground"
""")
        text, failure = receive(events, "A", "capture_failed")
        self.assertEqual(text, "foreground" + os.linesep)
        self.assertIn("缺少 DONE", failure["text"])
        self.next_command(session, events)

    def test_task_stdout_read_failure(self):
        session, events = self.start()
        original = studio._TaskChannel.__init__

        def broken_reader(task, process, tid):
            original(task, process, tid)
            task.stream.close()

        with patch.object(studio._TaskChannel, "__init__", broken_reader):
            session.execute("A", "Start-Sleep 60")
        failure = receive(events, "A", "capture_failed")[1]
        self.assertIn("读取", failure["text"])
        self.next_command(session, events)

    def test_abrupt_reader_return(self):
        session, events = self.start()
        with patch.object(session, "_read_task", lambda task, tokens: task.stream.close()):
            session.execute("A", "Start-Sleep 60")
        self.assertIn("线程", receive(events, "A", "capture_failed")[1]["text"])
        self.next_command(session, events)

    def test_output_dispatch_failure(self):
        session, events = self.start()

        def reject(event):
            if event["type"] == "output":
                raise RuntimeError("dispatch error")
            events.put(event)

        session.callback = reject
        session.execute("A", '"first"')
        self.assertIn("dispatch error", receive(events, "A", "capture_failed")[1]["text"])
        session.callback = events.put
        self.next_command(session, events)

    def test_done_dispatch_failure(self):
        session, events = self.start()

        def reject(event):
            if event["type"] == "done":
                raise RuntimeError("missing delivery")
            events.put(event)

        session.callback = reject
        session.execute("A", '"first"')
        self.assertIn("missing delivery", receive(events, "A", "capture_failed")[1]["text"])
        session.callback = events.put
        self.next_command(session, events)


def application():
    """Use production task/terminal handlers with deterministic Tk scheduling."""
    app = object.__new__(studio.LocalAIStudio)
    app.normal_session = app.admin_session = None
    app._task_owner = app.current_task = None
    app._session_keys = {}
    app._pending_delivery = {}
    app.active_session = "normal"
    app.current_output = []
    app.pending = queue.Queue()
    app.after = lambda delay, fn, *args: app.pending.put((fn, args)) if not delay else None
    for name in ("input_text", "run_button", "clear_input_button", "paste_button", "task_status",
                 "prompt_frame", "session_var", "session_status", "_append_output", "_save_report"):
        setattr(app, name, Mock())
    return app


def pump(app, until):
    limit = time.monotonic() + 20
    while not until():
        fn, args = app.pending.get(timeout=max(0, limit - time.monotonic()))
        fn(*args)


def submit(app, code):
    app.input_text.get.return_value = code
    app.run_command()
    return app.current_task["id"]


class UIStateTests(unittest.TestCase):
    def setUp(self):
        self.app = application()
        self.owner = SimpleNamespace(alive=True, fault=None, current_id="A", stop_and_restart=Mock())
        self.other = SimpleNamespace(alive=True, fault=None, current_id="X", stop_and_restart=Mock())
        self.app.normal_session = self.owner
        self.app.admin_session = self.other
        self.app._task_owner = self.owner
        self.app.current_task = dict(id="A", session="normal", started_perf=time.perf_counter())
        self.app.current_output = ["partial"]

    def test_admin_transport_failure_restores_ui(self):
        app = self.app
        client, helper = socket.socketpair()
        with helper:
            admin = studio.AdminSessionClient(client, app._session_callback("admin"))
            app.admin_session = app._task_owner = admin
            app.current_task["session"] = app.active_session = "admin"
            admin.execute("A", "long command")
            self.assertIn(b'"exec"', helper.recv(1024))
            helper.sendall(b'{"type":"event","event":\n')
            pump(app, lambda: app.current_task is None)
            admin.reader_thread.join(5)
            self.assertFalse(admin.alive)
            self.assertFalse(app.last_output_complete)
            self.assertIn("管理员会话读取", app.last_result)
            self.assertEqual(app.active_session, "normal")
            app.run_button.configure.assert_called_with(state="normal")

    def test_reset_and_done_once(self):
        for kind in ("reset", "done", "reset", "capture_failed"):
            self.app._handle_session_event("normal", dict(type=kind, id="A", exit_code=0, text="stop"))
        self.app._save_report.assert_called_once()
        report = self.app._save_report.call_args.args[0]
        self.assertEqual((report["status"], report["exit_code"]), ("stopped", 130))
        self.assertFalse(self.app.last_output_complete)
        self.assertIn("partial", report["output"])
        self.assertIn("输出未完整交付", report["output"])

    def test_done_before_reset_or_failure(self):
        for kind in ("done", "reset", "done", "capture_failed"):
            self.app._handle_session_event("normal", dict(type=kind, id="A", exit_code=1, text="late"))
        self.app._save_report.assert_called_once()
        self.assertEqual(self.app._save_report.call_args.args[0]["status"], "failed")
        self.assertTrue(self.app.last_output_complete)

    def test_admin_reset_does_not_finish_normal(self):
        self.app._handle_session_event("admin", dict(type="reset", id="A", text="wrong session"))
        self.assertEqual(self.app.current_task["id"], "A")
        self.app._save_report.assert_not_called()

    def test_normal_reset_does_not_finish_admin(self):
        self.app.current_task["session"] = "admin"
        self.app._task_owner = self.other
        self.app._handle_session_event("normal", dict(type="reset", id="A", text="wrong session"))
        self.assertEqual(self.app.current_task["id"], "A")
        self.app._save_report.assert_not_called()

    def test_queued_events_from_replaced_admin_client(self):
        app = self.app
        app.current_task["session"] = "admin"
        old = app._session_callback("admin")
        for kind in ("output", "prompt", "done", "reset", "disconnected", "capture_failed"):
            old(dict(type=kind, id="A", text="stale", exit_code=0))
        new = app._session_callback("admin")
        new(dict(type="output", id="A", text="current"))
        pump(app, app.pending.empty)
        self.assertEqual(app.current_output, ["partial", "current"])
        self.assertIsNotNone(app.admin_session)
        app._save_report.assert_not_called()

    def test_old_task_events_in_same_session(self):
        for kind in ("output", "prompt", "done", "reset", "capture_failed"):
            self.app._handle_session_event("normal", dict(type=kind, id="old", exit_code=0, text="late"))
        self.assertEqual(self.app.current_output, ["partial"])
        self.assertEqual(self.app.current_task["id"], "A")
        self.app._append_output.assert_not_called()

    def test_confirmation_dialog_reentrancy(self):
        def finish(*args):
            self.app._handle_session_event("normal", dict(type="done", id="A", exit_code=0))
            return True

        with patch.object(studio.messagebox, "askyesno", side_effect=finish):
            self.app.stop_session()
        self.owner.stop_and_restart.assert_not_called()
        self.other.stop_and_restart.assert_not_called()

    def test_lost_prompt_does_not_wait_for_user_forever(self):
        app = self.app
        post = app._session_callback("normal")
        post(dict(type="prompt", id="A", prompt="waiting"))
        app.pending.get_nowait()  # Tk accepted this callback but did not run it
        with patch.object(studio.time, "monotonic", return_value=time.monotonic() + 20):
            app._watch_task("A")
        self.owner.stop_and_restart.assert_called_once_with("A")
        self.assertIsNone(app.current_task)
        self.assertFalse(app.last_output_complete)

    def test_dropped_output_cannot_be_reported_successful(self):
        app = self.app
        post = app._session_callback("normal")
        post(dict(type="output", id="A", text="lost"))
        app.pending.get_nowait()
        post(dict(type="done", id="A", exit_code=0))
        self.owner.current_id = None
        pump(app, app.pending.empty)
        self.assertFalse(app.last_output_complete)
        self.assertIn("未送达", app.last_result)

    def test_stale_idle_host_notices_ignored_after_restart(self):
        app = self.app
        post = app._session_callback("normal")
        self.owner.protocol = {"ready": "old"}
        post(dict(type="session", epoch="old", text="expired message"))
        post(dict(type="ready", epoch="old"))
        self.owner.protocol = {"ready": "new"}
        pump(app, app.pending.empty)
        app._append_output.assert_not_called()
        app.session_status.configure.assert_not_called()

    def test_watchdog_dropped_terminal(self):
        self.owner.current_id = None
        self.app._watch_task("A", time.monotonic() - 5)
        self.app._watch_task("A")
        self.app._save_report.assert_called_once()
        self.assertFalse(self.app.last_output_complete)
        self.assertIn("未送达", self.app.last_result)
        self.app.input_text.configure.assert_called_with(state="normal")
        self.app.run_button.configure.assert_called_with(state="normal")


@unittest.skipUnless(HOST, "PowerShell required")
class LiveRecoveryTests(HostCase):
    def admin(self, app):
        # Real helper, TCP and PowerShell, with no UAC elevation in tests.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(10)
            token = os.urandom(16).hex()
            helper = threading.Thread(target=studio.elevated_helper,
                                      args=(*listener.getsockname(), token), daemon=True)
            helper.start()
            conn, _ = listener.accept()
        reader = conn.makefile("r", encoding="utf-8")
        self.assertEqual(json.loads(reader.readline()), {"type": "auth", "token": token})
        conn.sendall(b'{"ok":true}\n')
        client = studio.AdminSessionClient(conn, app._session_callback("admin"), reader)
        app.admin_session = client

        def cleanup():
            client.close()
            helper.join(10)
            client.reader_thread.join(5)
            reader.close()
            self.assertFalse(helper.is_alive())

        self.addCleanup(cleanup)
        return client

    def test_interleaved_sessions_and_switch_during_stop(self):
        app = application()
        normal, _ = self.start(app._session_callback("normal"))
        app.normal_session = normal
        admin = self.admin(app)
        for current, other, owner, idle in (("normal", "admin", normal, admin),
                                             ("admin", "normal", admin, normal)):
            app.active_session = current
            task_id = submit(app, '[Console]::WriteLine("started"); Start-Sleep -Seconds 60')
            pump(app, lambda: "started" in "".join(app.current_output))
            idle.execute("parallel", '[Console]::Write("other-side")')
            pump(app, lambda: idle.current_id is None)
            self.assertNotIn("other-side", "".join(app.current_output))
            self.assertEqual(owner.current_id, task_id)
            app.active_session = other
            with patch.object(studio.messagebox, "askyesno", return_value=True):
                app.stop_session()
            pump(app, lambda: app.current_task is None)
            self.assertEqual(app._save_report.call_args.args[0]["status"], "stopped")
            self.assertFalse(app.last_output_complete)
            self.assertTrue(idle.alive)
            app.active_session = current
            submit(app, '[Console]::Write("after")')
            pump(app, lambda: app.current_task is None)
            self.assertEqual(app._save_report.call_args.args[0]["output"], "after")
        self.assertEqual(app._save_report.call_count, 4)

    def test_exit_restores_ui_and_next_task(self):
        app = application()
        app.normal_session, _ = self.start(app._session_callback("normal"))
        submit(app, "[Environment]::Exit(23)")
        pump(app, lambda: app.current_task is None)
        report = app._save_report.call_args.args[0]
        self.assertEqual(report["status"], "capture_failed")
        self.assertIsNone(report["exit_code"])
        self.assertIn("未完整交付", report["output"])
        app.input_text.configure.assert_called_with(state="normal")
        app.run_button.configure.assert_called_with(state="normal")
        submit(app, '[Console]::Write("recovered")')
        pump(app, lambda: app.current_task is None)
        self.assertEqual(app._save_report.call_args.args[0]["output"], "recovered")
        self.assertTrue(app.last_output_complete)
        self.assertEqual(app._save_report.call_count, 2)

    def test_all_dispatch_fails_watchdog_recovers(self):
        app = application()
        session, _ = self.start()
        app.normal_session = session

        def fail(_):
            raise RuntimeError("dispatch unavailable")

        session.callback = fail
        task_id = submit(app, '"result"')
        limit = time.monotonic() + 10
        while not session.fault and time.monotonic() < limit:
            time.sleep(.01)
        app._watch_task(task_id)
        self.assertIsNone(app.current_task)
        self.assertIn("dispatch unavailable", app.last_result)
        app.run_button.configure.assert_called_with(state="normal")
        session.callback = app._session_callback("normal")
        submit(app, '"next"')
        pump(app, lambda: app.current_task is None)
        self.assertTrue(app.last_output_complete)
        self.assertEqual(app._save_report.call_count, 2)
