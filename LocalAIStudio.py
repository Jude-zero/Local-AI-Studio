# -*- coding: utf-8 -*-
"""Local AI Studio - lightweight ChatGPT-to-Windows execution bridge."""
from __future__ import annotations

import base64
import codecs
import ctypes
import gzip
import io
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import weakref
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "Local AI Studio"
APP_VERSION = "1.0.13"
DONE_PREFIX = "__LOCALAI_DONE__|"
ERROR_PREFIX = "__LOCALAI_ERROR__|"
PROMPT_PREFIX = "__LOCALAI_PROMPT__|"
READY_PREFIX = "__LOCALAI_READY__"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def protocol_tokens(nonce: str) -> dict:
    """Build per-session protocol markers that ordinary command output cannot predict."""
    return {
        "done": f"__LOCALAI_{nonce}_DONE__|",
        "error": f"__LOCALAI_{nonce}_ERROR__|",
        "prompt": f"__LOCALAI_{nonce}_PROMPT__|",
        "ready": f"__LOCALAI_{nonce}_READY__",
    }


def set_system_clipboard_text(text: str) -> None:
    """Write Unicode text to the Windows clipboard and verify the stored value.

    Uses the native Win32 clipboard API instead of Tk's delayed clipboard
    ownership, which can report success before another application can paste.
    """
    if not isinstance(text, str):
        raise TypeError("剪贴板内容必须是文本。")

    if "\0" in text:
        raise ValueError("内容含有 Windows 文本剪贴板无法完整保存的空字符。")

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    GMEM_MOVEABLE = 0x0002
    CF_UNICODETEXT = 13

    # EmptyClipboard assigns ownership to the HWND passed to OpenClipboard.
    # With NULL ownership Windows can reject SetClipboardData.
    user32.GetActiveWindow.restype = ctypes.c_void_p
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.IsWindow.restype = ctypes.c_int
    owner = user32.GetActiveWindow()
    if not owner and tk._default_root is not None:
        owner = tk._default_root.winfo_id()
    if not owner or not user32.IsWindow(owner):
        raise OSError("没有可用的应用窗口，无法安全写入剪贴板。")

    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.EmptyClipboard.restype = ctypes.c_int
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    normalized_text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    payload = (normalized_text + "\0").encode("utf-16le")
    memory = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
    if not memory:
        raise OSError("无法为剪贴板分配内存。")

    def close():
        if not user32.CloseClipboard():
            raise OSError("无法关闭 Windows 剪贴板，未能确认复制结果。")

    transferred = False
    try:
        pointer = kernel32.GlobalLock(memory)
        if not pointer:
            raise OSError("无法锁定剪贴板内存。")
        try:
            ctypes.memmove(pointer, payload, len(payload))
        finally:
            kernel32.GlobalUnlock(memory)

        for attempt in range(10):
            if attempt:
                time.sleep(0.04)
            if not user32.OpenClipboard(owner):
                continue
            try:
                if user32.EmptyClipboard() and user32.SetClipboardData(CF_UNICODETEXT, memory):
                    transferred = True
                    break
            finally:
                close()
        if not transferred:
            raise OSError("剪贴板被占用或 Windows 拒绝写入，复制失败。")
    finally:
        if not transferred:
            kernel32.GlobalFree(memory)

    # After ownership transfer retry only the read. Never overwrite a newer
    # copy from another application. Bound the read by the OS allocation.
    for attempt in range(10):
        if attempt:
            time.sleep(0.04)
        if not user32.OpenClipboard(owner):
            continue
        try:
            stored = user32.GetClipboardData(CF_UNICODETEXT)
            if not stored:
                continue
            size = kernel32.GlobalSize(stored)
            if not size:
                continue
            pointer = kernel32.GlobalLock(stored)
            if not pointer:
                continue
            try:
                if size < len(payload) or ctypes.string_at(pointer, len(payload)) != payload:
                    raise OSError("剪贴板回读内容与原文不一致，可能已被其他程序更改。")
            finally:
                kernel32.GlobalUnlock(stored)
            return
        finally:
            close()
    raise OSError("剪贴板已写入，但多次回读仍失败，无法确认复制结果。")


def _copy_feedback(label, text):
    # Count logical characters and lines, including trailing blank lines.
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = body.count("\n") + 1 if body else 0
    return f"{label}已复制并验证 · {len(body):,} 字符 · {lines:,} 行"


def default_data_dir() -> Path:
    # Portable mode: keep all user data beside the application package.
    # The whole folder can be moved or backed up as one unit.
    return Path(__file__).resolve().parent / "Local-AI-Studio-Data"


def app_config_dir() -> Path:
    # Store config.json inside the bundled data folder instead of AppData.
    p = default_data_dir()
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_config() -> dict:
    blender_candidates = [
        Path("D:/AI/Blender/blender.exe"),
        Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"),
    ]
    blender = next((str(p) for p in blender_candidates if p.exists()), "")
    ffmpeg = shutil.which("ffmpeg.exe") or shutil.which("ffmpeg") or ""
    data = default_data_dir()
    return {
        "blender_path": blender,
        "ffmpeg_path": ffmpeg,
        "comfy_url": "http://127.0.0.1:8188",
        "data_dir": str(data),
        "projects_dir": str(data / "projects"),
        "outputs_dir": str(data / "outputs"),
        "reports_dir": str(data / "reports"),
        "assets_dir": str(data / "assets"),
        "save_history_reports": True,
    }


def load_config() -> dict:
    cfg = default_config()
    try:
        path = app_config_dir() / "config.json"
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
            else:
                raise ValueError("配置文件根节点必须是 JSON 对象。")
    except Exception as exc:
        messagebox.showwarning(
            "配置读取失败",
            f"无法读取本地配置，当前将使用默认设置。原配置文件不会自动删除。\n\n{exc}"
        )
    return cfg


def save_config(cfg: dict) -> None:
    path = app_config_dir() / "config.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def ensure_dirs(cfg: dict) -> list:
    errors = []
    for key in ("data_dir", "projects_dir", "outputs_dir", "reports_dir", "assets_dir"):
        value = str(cfg.get(key, "")).strip()
        if not value:
            errors.append(f"{key} 未配置目录路径。")
            continue
        try:
            Path(value).mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            errors.append(f"{key}：{value}（{exc}）")
    return errors


def ps_executable() -> str:
    found = shutil.which("powershell.exe") or shutil.which("powershell")
    if found:
        return found
    candidate = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(candidate)


BOOTSTRAP_PS = r'''
$ErrorActionPreference = 'Continue'
try {
    [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch {
    [Console]::Error.WriteLine("UTF-8 initialization failed: " + $_.ToString())
}

# Each EXEC has its own inherited stdout/stderr. Changing Console.Out alone
# would still leave native descendants writing into the persistent host pipe.
try {
    Add-Type -ErrorAction Stop -TypeDefinition @'
using System;
using System.IO;
using System.IO.Pipes;
using System.Text;
using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;

public sealed class LocalAIOutput : IDisposable {
    [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int id);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool SetStdHandle(int id, IntPtr h);
    [DllImport("kernel32.dll")] static extern bool SetHandleInformation(IntPtr h, uint mask, uint flags);
    [DllImport("libc")] static extern int dup(int fd);
    [DllImport("libc")] static extern int fcntl(int fd, int cmd, int flags);
    [DllImport("libc")] static extern int dup2(int src, int dst);
    [DllImport("libc")] static extern int close(int fd);
    // ConsoleHost may cache this facade. An ExecutionContext retains its own
    // route even after the foreground pipeline has moved to a different EXEC.
    static readonly object gate = new object();
    static readonly TextWriter control = Console.Out;
    static readonly TextReader commands = CommandReader();
    static TextReader CommandReader() {
        if (Environment.OSVersion.Platform == PlatformID.Win32NT) {
            if (!SetHandleInformation(GetStdHandle(-10), 1, 0))
                throw new IOException("Cannot isolate command input");
            return Console.In;
        }
        int fd = dup(0);
        if (fcntl(fd, 2, 1) < 0) throw new IOException("Cannot save command input");
        return new StreamReader(new FileStream(new SafeFileHandle(new IntPtr(fd), true),
            FileAccess.Read), new UTF8Encoding(false));
    }
    static readonly bool win = Environment.OSVersion.Platform == PlatformID.Win32NT;
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path, uint access, uint share, IntPtr security,
        uint disposition, uint flags, IntPtr template);
    [DllImport("libc")] static extern int open(string path, int flags);
    static readonly SafeFileHandle discard = OpenIdle();
    static SafeFileHandle OpenIdle() {
        SafeFileHandle h = win ? CreateFile("NUL", 0xc0000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero)
            : new SafeFileHandle(new IntPtr(open("/dev/null", 2)), true);
        if (h.IsInvalid || (win && !SetHandleInformation(h.DangerousGetHandle(), 1, 1)))
            throw new IOException("Cannot open idle handle");
        return h;
    }
    static readonly IntPtr idle = discard.DangerousGetHandle();
    static readonly System.Threading.AsyncLocal<LocalAIOutput> route =
        new System.Threading.AsyncLocal<LocalAIOutput>(Changed);
    static LocalAIOutput foreground;
    static int retired, retiredWorkers;
    int contexts, workers;
    bool closed, isolated, warned, uncertain;
    public bool Incomplete { get; private set; }

    // UnsafeQueueUserWorkItem does not carry AsyncLocal values. A callback
    // already running at the boundary can launch a process at any point in B.
    // A queued count is available on modern .NET but not on Framework 4.x.
    static readonly System.Reflection.PropertyInfo pendingWork =
        typeof(System.Threading.ThreadPool).GetProperty("PendingWorkItemCount");
    static bool PoolBusy() {
        int max, available, unused;
        System.Threading.ThreadPool.GetMaxThreads(out max, out unused);
        System.Threading.ThreadPool.GetAvailableThreads(out available, out unused);
        int caller = System.Threading.Thread.CurrentThread.IsThreadPoolThread ? 1 : 0;
        return max - available > caller ||
            (pendingWork != null && (long)pendingWork.GetValue(null, null) != 0);
    }
    // A standalone Thread started with SuppressFlow is invisible both to
    // AsyncLocal and to ThreadPool counters. Keep the pre-user-code baseline:
    // an unknown thread is never promoted just because it survived another EXEC.
    static readonly System.Collections.Generic.HashSet<int> hostThreads =
        new System.Collections.Generic.HashSet<int>();
    [DllImport("kernel32.dll")] static extern int GetCurrentThreadId();
    static bool HasExtraThreads(bool baseline) {
        using (var proc = System.Diagnostics.Process.GetCurrentProcess()) {
            foreach (System.Diagnostics.ProcessThread thread in proc.Threads) {
                int id = thread.Id;
                if (baseline) hostThreads.Add(id);
                if (hostThreads.Contains(id)) continue;
                if (!win) {
                    // CoreCLR starts GC and pool workers lazily on the Linux
                    // test host. Pool work is checked independently by PoolBusy.
                    try {
                        string name = File.ReadAllText("/proc/self/task/" + id + "/comm").Trim();
                        if (name == ".NET BGC" || name == ".NET TP Worker") continue;
                    } catch (FileNotFoundException) { continue; }
                      catch (DirectoryNotFoundException) { continue; }
                }
                return true;
            }
        }
        return false;
    }

    readonly TextWriter output = Console.Out, error = Console.Error;
    readonly IntPtr savedOut, savedErr;
    readonly StreamWriter writer;
    readonly StreamReader input;

    static readonly int commandThread = System.Threading.Thread.CurrentThread.ManagedThreadId;
    public static string ReadCommand() {
        if (System.Threading.Thread.CurrentThread.ManagedThreadId != commandThread || foreground != null)
            throw new InvalidOperationException("Not the command loop");
        return commands.ReadLine();
    }

    // Console.In is process-wide. Never publish a task reader or the EXEC reader
    // there: a cached Console.In must check the caller on every read.
    sealed class InputRouter : TextReader {
        static TextReader Current {
            get {
                LocalAIOutput owner = route.Value;
                if (owner == null || owner != foreground || owner.closed ||
                    System.Threading.Thread.CurrentThread.ManagedThreadId != commandThread)
                    return TextReader.Null;
                return owner.input;
            }
        }
        public override int Peek() { return Current.Peek(); }
        public override int Read() { return Current.Read(); }
        public override int Read(char[] buffer, int index, int count) {
            return Current.Read(buffer, index, count);
        }
        public override string ReadLine() { return Current.ReadLine(); }
    }
    static readonly InputRouter consoleInput = new InputRouter();
    static LocalAIOutput() {
        Console.SetIn(consoleInput);
        HasExtraThreads(true);
    }

    // Read-Host uses the private command stream. Native stdin never carries
    // protocol replies, even if someone opens the raw standard input handle.
    public static string ReadReply(string id) {
        if (System.Threading.Thread.CurrentThread.ManagedThreadId != commandThread ||
            foreground == null || route.Value != foreground)
            throw new InvalidOperationException("Not the foreground command");
        string prefix = "INPUT|" + id + "|";
        string line = commands.ReadLine();
        if (line == null || !line.StartsWith(prefix, StringComparison.Ordinal))
            throw new IOException("Unexpected input owner");
        return Encoding.UTF8.GetString(Convert.FromBase64String(line.Substring(prefix.Length)));
    }

    public static void Idle(string message) { control.WriteLine(message); control.Flush(); }

    // Runtime workers can briefly resume an old ExecutionContext too. Restore
    // foreground handles when they leave. Report actual writes, not transitions.
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool PeekNamedPipe(IntPtr h, IntPtr data, uint size, IntPtr read,
        out int available, IntPtr left);
    [DllImport("libc")] static extern int ioctl(int fd, uint request, out int available);
    static readonly AnonymousPipeServerStream quarantine = CreateQuarantine();

    // The drain and the completion check share gate. There is no gap in which
    // data has left the pipe but has not yet invalidated the foreground result.
    static int PendingBytes() {
        int available;
        IntPtr h = quarantine.SafePipeHandle.DangerousGetHandle();
        bool ok = win ? PeekNamedPipe(h, IntPtr.Zero, 0, IntPtr.Zero, out available, IntPtr.Zero)
                      : ioctl(h.ToInt32(), 0x541B, out available) == 0; // Linux FIONREAD
        if (!ok) throw new IOException("Cannot inspect isolated output");
        return available;
    }

    static AnonymousPipeServerStream CreateQuarantine() {
        var sink = new AnonymousPipeServerStream(PipeDirection.In, HandleInheritability.Inheritable);
        var drain = new System.Threading.Thread(() => {
            byte[] buffer = new byte[8192];
            try {
                for (;;) {
                    lock (gate) {
                        int count = PendingBytes();
                        if (count > 0) {
                            if (sink.Read(buffer, 0, Math.Min(count, buffer.Length)) == 0) return;
                            if (foreground != null && foreground.usedQuarantine) Warn();
                            continue;
                        }
                    }
                    System.Threading.Thread.Sleep(25);
                }
            } catch (IOException) { Environment.Exit(1); }
        });
        drain.IsBackground = true;
        drain.Start();
        return sink;
    }

    static void Warn() {
        lock (gate) {
            if (foreground != null && !foreground.warned) {
                foreground.warned = true;
                foreground.Incomplete = true;
                Idle("已隔离无法确认归属的后台输出。若原生程序需要交互，请在后台任务退出后重试。");
            }
        }
    }

    bool usedQuarantine;
    IntPtr replyHandle, outputHandle;
    void Bind() {
        isolated = uncertain || retired != 0;
        if (isolated) usedQuarantine = true;
        uint inherit = isolated ? 0u : 1u;
        if (win && (!SetHandleInformation(replyHandle, 1, inherit) ||
                    !SetHandleInformation(outputHandle, 1, inherit)))
            throw new IOException("Cannot change task handle inheritance");
        if (isolated) {
            IntPtr h = quarantine.ClientSafePipeHandle.DangerousGetHandle();
            Redirect(idle, h, h);
        } else Redirect(replyHandle, outputHandle, outputHandle);
    }

    static void Changed(System.Threading.AsyncLocalValueChangedArgs<LocalAIOutput> args) {
        lock (gate) {
            LocalAIOutput old = args.PreviousValue, next = args.CurrentValue;
            int worker = System.Threading.Thread.CurrentThread.IsThreadPoolThread ? 1 : 0;
            // Framework has no portable pool thread name. Idle pool threads
            // observed here are safe to recognize because PoolBusy checks work.
            if (win && worker != 0) hostThreads.Add(GetCurrentThreadId());
            if (old != null) {
                old.contexts--;
                old.workers -= worker;
                if (old.closed) {
                    retired--;
                    retiredWorkers -= worker;
                    System.Threading.Monitor.PulseAll(gate);
                }
            }
            if (next != null) {
                next.contexts++;
                next.workers += worker;
                if (next.closed) { retired++; retiredWorkers += worker; }
            }
            if (foreground != null && foreground.isolated != (foreground.uncertain || retired != 0)) {
                // Exceptions in runtime context notifications cannot be propagated.
                try { foreground.Bind(); }
                catch { Environment.Exit(1); }
            }
        }
    }

    sealed class Router : TextWriter {
        public override Encoding Encoding { get { return Encoding.UTF8; } }
        void Send(Action<TextWriter> write) {
            lock (gate) {
                LocalAIOutput owner = route.Value;
                if (owner != null && !owner.closed) write(owner.writer);
                else Warn();
            }
        }
        public override void Write(char c) { Send(w => w.Write(c)); }
        public override void Write(string s) { Send(w => w.Write(s)); }
        public override void Write(char[] c, int i, int n) { Send(w => w.Write(c, i, n)); }
        public override void WriteLine(string s) { Send(w => w.WriteLine(s)); }
        public override void Flush() { Send(w => w.Flush()); }
    }
    static readonly Router router = new Router();

    static void Redirect(IntPtr stdin, IntPtr stdout, IntPtr stderr) {
        bool ok = win ? SetStdHandle(-10, stdin) && SetStdHandle(-11, stdout) && SetStdHandle(-12, stderr)
                      : dup2(stdin.ToInt32(), 0) >= 0 && dup2(stdout.ToInt32(), 1) >= 0 && dup2(stderr.ToInt32(), 2) >= 0;
        if (!ok) throw new IOException("Cannot redirect task I/O");
    }

    static FileStream Open(string target, FileAccess access) {
        return win ? new FileStream(new SafeFileHandle(new IntPtr(long.Parse(target)), true), access)
                   : new FileStream(target, FileMode.Open, access, FileShare.ReadWrite);
    }

    public LocalAIOutput(string target) {
        string[] paths = target.Split('|');
        if (win) {
            savedOut = GetStdHandle(-11);
            savedErr = GetStdHandle(-12);
            if (!SetHandleInformation(savedOut, 1, 0) || !SetHandleInformation(savedErr, 1, 0))
                throw new IOException("Cannot isolate session handles");
        } else {
            savedOut = new IntPtr(dup(1));
            savedErr = new IntPtr(dup(2));
            if (fcntl(savedOut.ToInt32(), 2, 1) < 0 || fcntl(savedErr.ToInt32(), 2, 1) < 0)
                throw new IOException("Cannot save session handles");
        }
        FileStream pipe = Open(paths[0], FileAccess.Write);
        FileStream replies = Open(paths[1], FileAccess.Read);
        writer = new StreamWriter(pipe, new UTF8Encoding(false));
        writer.AutoFlush = true;
        input = new StreamReader(replies, new UTF8Encoding(false));
        replyHandle = replies.SafeFileHandle.DangerousGetHandle();
        outputHandle = pipe.SafeFileHandle.DangerousGetHandle();
        try {
            lock (gate) {
                // Give outstanding runtime callbacks a chance to release their
                // contexts. Never assume a timeout means a writer has exited.
                var elapsed = System.Diagnostics.Stopwatch.StartNew();
                while ((retiredWorkers > 0 || PoolBusy()) && elapsed.ElapsedMilliseconds < 250)
                    System.Threading.Monitor.Wait(gate, 10);
                // Latch uncertainty for the entire EXEC, even if a tracked
                // context later exits. The time budget never authorizes I/O.
                uncertain = HasExtraThreads(false) || PoolBusy();
                foreground = this;
                Bind();
                route.Value = this;
            }
            Console.SetIn(consoleInput);
            Console.SetOut(router);
            Console.SetError(router);
        } catch { Dispose(); throw; }
    }

    public void Dispose() {
        lock (gate) {
            if (closed) return;
            if (usedQuarantine && PendingBytes() > 0) Warn();
            closed = true;
            retired += contexts;
            retiredWorkers += workers;
            foreground = null;
            route.Value = null;
            Redirect(idle, savedOut, savedErr);
        }
        try {
            Console.SetIn(consoleInput);
            Console.SetOut(output);
            Console.SetError(error);
        } finally {
            if (!win) { close(savedOut.ToInt32()); close(savedErr.ToInt32()); }
            input.Dispose();
            writer.Dispose();
        }
    }
}
'@
} catch {
    [Console]::Error.WriteLine($_.ToString())
    exit 1
}

function global:Read-Host {
    [CmdletBinding()]
    param(
        [Parameter(Position=0)][string]$Prompt,
        [switch]$AsSecureString
    )
    $p = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$Prompt))
    $secureFlag = if ($AsSecureString) { '1' } else { '0' }
    [Console]::Out.WriteLine('__LOCALAI_PROMPT__|' + $p + '|' + $secureFlag)
    [Console]::Out.Flush()
    $value = [LocalAIOutput]::ReadReply($__LOCALAI_TaskId)
    if ($AsSecureString) {
        # Avoid Desktop's Security module autoload during an active prompt.
        $secure = [System.Security.SecureString]::new()
        foreach ($character in $value.ToCharArray()) { $secure.AppendChar($character) }
        return $secure
    }
    return $value
}

function __LOCALAI_WriteError($record, $fallback = $false) {
    $message = $record.ToString()
    $prefix = '__LOCALAI_ERROR__|'
    if ($fallback) {
        $prefix += 'fallback|' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($message)) + '|'
    }
    if ($record.InvocationInfo -and $record.InvocationInfo.PositionMessage) {
        $message += "`n" + $record.InvocationInfo.PositionMessage.Trim()
    }
    $payload = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($message))
    [Console]::Out.WriteLine($prefix + $payload)
}

# Desktop's first Out-Default error display starts a persistent CLR thread.
# Initialize the actual console formatter before freezing the host thread set.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $__LOCALAI_StartupOut = [Console]::Out
    $__LOCALAI_StartupErr = [Console]::Error
    $__LOCALAI_Probe = [IO.StringWriter]::new()
    try {
        [Console]::SetOut($__LOCALAI_Probe)
        [Console]::SetError($__LOCALAI_Probe)
        & { Write-Error 'LocalAI startup probe' -ErrorId LocalAIStartupProbe } 2>&1 | Microsoft.PowerShell.Core\Out-Default
    } finally {
        [Console]::SetOut($__LOCALAI_StartupOut)
        [Console]::SetError($__LOCALAI_StartupErr)
    }
    if ($Error.Count -and $Error[0].FullyQualifiedErrorId -like 'LocalAIStartupProbe*') {
        $Error.RemoveAt(0)
    } else {
        [Console]::Error.WriteLine($__LOCALAI_Probe.ToString())
    }
    $__LOCALAI_Probe.Dispose()
}
$ProgressPreference = $__LOCALAI_StartupProgress
[Console]::Out.WriteLine('__LOCALAI_READY__')
[Console]::Out.Flush()
while ($true) {
    # A separate loop witness also covers a lost DONE and RETURN pair.
    if ($__LOCALAI_Completed) {
        [LocalAIOutput]::Idle('__LOCALAI_IDLE__|' + $__LOCALAI_Completed)
        $__LOCALAI_Completed = $null
    }
    $line = [LocalAIOutput]::ReadCommand()
    if ($null -eq $line) { break }
    if ($line -eq 'QUIT') { break }
    if ($line.StartsWith('EXEC|')) {
        $parts = $line.Split('|', 4)
        if ($parts.Length -lt 4) { continue }
        $__LOCALAI_TaskId = $parts[1]
        try {
            $__LOCALAI_Target = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[2]))
            $__LOCALAI_Channel = [LocalAIOutput]::new($__LOCALAI_Target)
        } catch {
            [Console]::Error.WriteLine($_.ToString())
            exit 1
        }
        try {
            $code = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[3]))
            $global:LASTEXITCODE = 0
            $__LOCALAI_ErrorBefore = @($global:Error)
            $__LOCALAI_ExitCode = 0
            # Dot-source to keep variables/functions in the persistent scope.
            # Out-Default ends formatting per EXEC and allows native console I/O.
            # Capture status inside the block, before the formatter can change it.
            $__LOCALAI_Failure = $null
            function __LOCALAI_Run {
                try {
                    Invoke-Expression -Command $code
                    $__LOCALAI_Ok = $?
                    if (-not $__LOCALAI_Ok) { $__LOCALAI_ExitCode = 1 }
                    if ($global:LASTEXITCODE -is [int] -and $global:LASTEXITCODE -ne 0) {
                        $__LOCALAI_ExitCode = [int]$global:LASTEXITCODE
                    }
                } catch {
                    $__LOCALAI_ExitCode = 1
                    $__LOCALAI_Failure = $_
                }
            }
            # Widen only explicit, unredirected display tables. Work backwards
            # to preserve AST offsets, including inline comments and UTF-16 text.
            # Leave native I/O, assignments and user-specified sinks untouched.
            if ($code -match '(?i)\b(format-table|ft)\b') {
                $__LOCALAI_Ast = [System.Management.Automation.Language.Parser]::ParseInput(
                    $code, [ref]$null, [ref]$null)
                $__LOCALAI_Statements = $__LOCALAI_Ast.EndBlock.Statements
                for ($__LOCALAI_i = $__LOCALAI_Statements.Count - 1; $__LOCALAI_i -ge 0; $__LOCALAI_i--) {
                    $__LOCALAI_Pipe = $__LOCALAI_Statements[$__LOCALAI_i]
                    if ($__LOCALAI_Pipe -isnot [System.Management.Automation.Language.PipelineAst]) { continue }
                    $__LOCALAI_Last = $__LOCALAI_Pipe.PipelineElements[-1]
                    if ($__LOCALAI_Last -is [System.Management.Automation.Language.CommandAst] -and
                        !$__LOCALAI_Last.Redirections.Count -and
                        $__LOCALAI_Last.GetCommandName() -in @('Format-Table', 'ft', 'Microsoft.PowerShell.Utility\Format-Table')) {
                        $code = $code.Insert($__LOCALAI_Last.Extent.EndOffset,
                            ' | Microsoft.PowerShell.Utility\Out-String -Stream -Width 262144')
                    }
                }
            }
            . __LOCALAI_Run 2>&1 | Microsoft.PowerShell.Core\Out-Default
            # Keep the baseline $Error fallback for non-rendered records (e.g.
            # SilentlyContinue). Send these in chronological order, before DONE.
            $__LOCALAI_New = [System.Collections.Generic.Stack[object]]::new()
            foreach ($__LOCALAI_Err in $global:Error) {
                $__LOCALAI_Old = $false
                foreach ($__LOCALAI_Prev in $__LOCALAI_ErrorBefore) {
                    if ([object]::ReferenceEquals($__LOCALAI_Err, $__LOCALAI_Prev)) {
                        $__LOCALAI_Old = $true
                        break
                    }
                }
                if ($__LOCALAI_Old) { break }
                if ($__LOCALAI_ExitCode -eq 0) { $__LOCALAI_ExitCode = 1 }
                if ($null -eq $__LOCALAI_Failure -or
                    -not [object]::ReferenceEquals($__LOCALAI_Err.Exception, $__LOCALAI_Failure.Exception)) {
                    $__LOCALAI_New.Push($__LOCALAI_Err)
                }
            }
            foreach ($__LOCALAI_Err in $__LOCALAI_New) {
                __LOCALAI_WriteError $__LOCALAI_Err $true
            }
            if ($null -ne $__LOCALAI_Failure) {
                __LOCALAI_WriteError $__LOCALAI_Failure
            }
        } catch {
            __LOCALAI_WriteError $_
            $__LOCALAI_ExitCode = 1
        }
        [Console]::Error.Flush()
        [Console]::Out.Flush()
        [Console]::Out.WriteLine('__LOCALAI_DONE__|' + $__LOCALAI_TaskId + '|' + $__LOCALAI_ExitCode)
        [Console]::Out.Flush()
        try { $__LOCALAI_Channel.Dispose() } catch { exit 1 }
        # Ordered on the control pipe before RETURN, independent of DONE order.
        if ($__LOCALAI_Channel.Incomplete) {
            [LocalAIOutput]::Idle('__LOCALAI_INCOMPLETE__|' + $__LOCALAI_TaskId)
        }
        # Independent completion witness on the original session pipe.
        $__LOCALAI_Completed = $__LOCALAI_TaskId
        [Console]::Out.WriteLine('__LOCALAI_RETURN__|' + $__LOCALAI_TaskId)
        [Console]::Out.Flush()
    }
}
'''


def encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


class _OutputParser:
    """Decode a session stream. Output events are exact fragments, never implicit lines."""

    _native = re.compile(
        r"\[Y\].{0,160}yes|\(Y/N\)|\[Y/N\]|are you sure|do you want to continue|"
        r"continue\?\s*$|proceed\?\s*$", re.I
    )
    _xml_limit = 1024 * 1024
    _batch_limit = 128 * 1024

    def __init__(self, tokens, emit):
        self.tokens = tokens
        self.emit = emit
        self.control = re.compile("|".join(map(re.escape, tokens.values())))
        # Never emit a prefix of a session token at a chunk boundary.
        self.prefixes = {token[:i] for token in tokens.values() for i in range(1, len(token))}
        self.max_token = max(map(len, tokens.values()))
        self.decoder = codecs.getincrementaldecoder("utf-8")("backslashreplace")
        self.pending = ""
        self.fragments = []
        self.batch_chars = 0
        self.xml = None
        self.xml_started = False
        self.prompt_tail = ""
        self.prompt_shown = False
        self.continuation = False

    def _flush(self):
        if self.fragments:
            self.emit({"type": "output", "text": "".join(self.fragments)})
            self.fragments.clear()
            self.batch_chars = 0

    def _end_xml(self):
        # An incomplete envelope must not consume the next prompt or DONE.
        if self.xml is not None:
            self.fragments.append(self.xml.getvalue())
            self.xml = None

    @staticmethod
    def _xml_value(value):
        # CLIXML escapes individual UTF-16 units, including surrogate pairs.
        # Decode once, so an escaped literal "_x000A_" remains literal.
        value = re.sub(r"_x([0-9a-f]{4})_", lambda m: chr(int(m[1], 16)), value, flags=re.I)
        return value.encode("utf-16le", "surrogatepass").decode("utf-16le", "backslashreplace")

    def _xml_line(self, line):
        if not self.continuation and line.strip("\ufeff \t\r\n") == "#< CLIXML":
            self._end_xml()
            self.xml = io.StringIO()
            self.xml.write(line)
            self.xml_started = False
            return True
        if self.xml is None:
            return False
        if not self.xml_started and line.strip():
            if not line.lstrip("\ufeff \t").startswith(("<Objs", "<?xml")):
                self._end_xml()
                return False
            self.xml_started = True
        self.xml.write(line)
        if self.xml.tell() > self._xml_limit:
            self._end_xml()
            return True
        if "</Objs>" not in line and not re.fullmatch(r"\s*<Objs\b[^>]*/>\s*", line):
            return True
        raw = self.xml.getvalue()
        self.xml = None
        xml, end, suffix = raw.partition("</Objs>")
        if not end or suffix in ("\n", "\r\n"):
            suffix = ""
        try:
            root = ET.fromstring((xml + end).partition("\n")[2].lstrip("\ufeff \t\r\n"))
        except ET.ParseError:
            self.fragments.append(raw)
            return True
        if (root.tag.rsplit("}", 1)[-1] != "Objs" or (root.text or "").strip()
                or any((record.tail or "").strip() for record in root)):
            self.fragments.append(raw)
            return True
        messages = []
        for record in root:
            # PowerShell emits both string records and structured ErrorRecords.
            if record.tag.rsplit("}", 1)[-1] == "S" and len(record) == 0:
                value = record.text or ""
            else:
                value = next((n.text for n in record.iter() if n.get("N") == "Message" and n.text), None)
                if value is None:
                    value = next((n.text for n in record if n.tag.endswith("ToString") and n.text), None)
            if value is None:
                # Unknown schema: preserve the original envelope rather than
                # silently dropping records or reserializing untrusted XML.
                self.fragments.append(raw)
                return True
            value = self._xml_value(value)
            messages.append(value if value.endswith(("\n", "\r")) else value + "\n")
        self.fragments.extend(messages)
        if suffix:
            self._body(suffix)
        return True

    def _body(self, text):
        if not text or self._xml_line(text):
            return
        self.fragments.append(text)
        if self.prompt_shown:
            return
        probe = self.prompt_tail + text
        self.prompt_tail = probe[-180:]
        if self._native.search(probe):
            self.prompt_shown = True
            self._flush()
            self.emit({"type": "prompt", "prompt": self.prompt_tail.strip(), "secure": False, "mode": "native"})

    def _line(self, line):
        match = self.control.search(line)
        if not match:
            self._body(line)
            return
        self._body(line[:match.start()])
        self._end_xml()
        # A damaged record must not swallow a following prompt or DONE.
        start = match
        for following in self.control.finditer(line, match.end()):
            self._record(start.group(), line[start.end():following.start()])
            start = following
        self._record(start.group(), line[start.end():])

    def _record(self, token, payload_line):
        data = payload_line.rstrip("\r\n")
        try:
            if token == self.tokens["error"]:
                if data.startswith("fallback|"):
                    _, key, payload = data.split("|")
                    summary = base64.b64decode(key, validate=True).decode("utf-8", "backslashreplace")
                    message = base64.b64decode(payload, validate=True).decode("utf-8", "backslashreplace")
                    self._flush()
                    self.emit({"type": "fallback", "summary": summary, "text": message})
                else:
                    message = base64.b64decode(data, validate=True).decode("utf-8", "backslashreplace")
                    self.fragments.append("[错误] " + message + "\n")
                return
            if token == self.tokens["done"]:
                task_id, rc = data.split("|")
                event = {"type": "done", "id": task_id, "exit_code": int(rc)}
            elif token == self.tokens["prompt"]:
                prompt, secure = data.split("|")
                event = {"type": "prompt", "mode": "readhost", "secure": secure == "1",
                         "prompt": base64.b64decode(prompt, validate=True).decode("utf-8", "backslashreplace")}
            else:
                event = {"type": "ready"}
        except ValueError:
            self.fragments.append(payload_line)
            return
        self._flush()
        self.emit(event)

    def _partial(self, text):
        # Deliver unterminated native prompts immediately. Retain only possible
        # control data, incomplete XML, and a CR that could belong to a CRLF.
        marker = self.control.search(text)
        end = marker.start() if marker else len(text)
        if not marker:
            for i in range(max(0, end - self.max_token), end):
                if text[i] == "_" and text[i:] in self.prefixes:
                    end = i
                    break
            if end and text[end - 1] == "\r":
                end -= 1
        body = text[:end]
        if self.xml is not None:
            if (len(body) + self.xml.tell() <= self._xml_limit and
                    (body.lstrip().startswith("<") or not self._native.search(body[-180:]))):
                return text
            self._end_xml()
        if not self.continuation and "#< CLIXML".startswith(body.strip("\ufeff \t")) and len(body) < 64:
            return text
        if body:
            self.batch_chars += len(body)
            self._body(body)
            self.continuation = True
        return text[end:]

    def feed(self, data, final=False):
        chunk = self.pending + self.decoder.decode(data, final)
        pos = 0
        while (end := chunk.find("\n", pos)) != -1:
            self._line(chunk[pos:end + 1])
            self.prompt_shown = self.continuation = False
            self.prompt_tail = ""
            pos = end + 1
        tail = chunk[pos:]
        if final:
            self._line(tail)
            self._end_xml()
            self.pending = ""
        else:
            if pos:
                self._flush()
            self.pending = self._partial(tail) if tail else ""
            # Avoid making Tk re-layout a growing long line on every pipe read.
            # Prompts and control records always flush synchronously above.
            if 1024 <= self.batch_chars < self._batch_limit:
                return
        self._flush()


def _bootstrap_argument(script):
    # Windows CreateProcess limits the entire command line to 32767 UTF-16 units.
    payload = base64.b64encode(gzip.compress(script.encode("utf-8"))).decode("ascii")
    # Windows PowerShell serializes module autoload progress as CLIXML under
    # -EncodedCommand. Use an ASCII command and quiet only startup progress.
    return (
        "$__LOCALAI_StartupProgress=$ProgressPreference;$ProgressPreference='SilentlyContinue';"
        f"$bytes=[Convert]::FromBase64String('{payload}');"
        "$stream=[IO.Compression.GZipStream]::new([IO.MemoryStream]::new($bytes),"
        "[IO.Compression.CompressionMode]::Decompress);"
        "Invoke-Expression ([IO.StreamReader]::new($stream).ReadToEnd())"
    )


class _TaskChannel:
    """The reader and inherited write handle belong to one EXEC, never to the next."""
    def __init__(self, proc, task_id):
        self.proc = proc
        self.id = task_id
        self.done = None
        self.returned = False
        self.incomplete = False
        self.boundary = None
        self.reader = None
        self.generation = None
        self.wire_id = uuid.uuid4().hex
        self.dispatching = False
        self.directory = None
        self.keeper = self.input_keeper = None
        if os.name == "nt":
            import _winapi
            import msvcrt

            def duplicate(fd):
                return _winapi.DuplicateHandle(
                    _winapi.GetCurrentProcess(), msvcrt.get_osfhandle(fd),
                    proc._handle, 0, True, _winapi.DUPLICATE_SAME_ACCESS)

            read_fd, write_fd = os.pipe()
            try:
                input_fd, reply_fd = os.pipe()
                try:
                    self.target = f"{duplicate(write_fd)}|{duplicate(input_fd)}"
                except Exception:
                    os.close(reply_fd)
                    raise
                finally:
                    os.close(input_fd)
            except Exception:
                os.close(read_fd)
                raise
            finally:
                os.close(write_fd)
        else:
            self.directory = tempfile.TemporaryDirectory(prefix="las-")
            out = os.path.join(self.directory.name, "stdout")
            inp = os.path.join(self.directory.name, "stdin")
            self.target = out + "|" + inp
            os.mkfifo(out, 0o600)
            os.mkfifo(inp, 0o600)
            read_fd = os.open(out, os.O_RDONLY | os.O_NONBLOCK)
            self.keeper = os.open(out, os.O_WRONLY)
            self.input_keeper = os.open(inp, os.O_RDONLY | os.O_NONBLOCK)
            reply_fd = os.open(inp, os.O_WRONLY)
            os.set_blocking(read_fd, True)
        self.replies = os.fdopen(reply_fd, "wb")
        self.stream = os.fdopen(read_fd, "rb")

    def release(self):
        self.replies.close()
        if self.keeper is not None:
            os.close(self.keeper)
            os.close(self.input_keeper)
            self.keeper = self.input_keeper = None
            self.directory.cleanup()


class PowerShellSession:
    """One persistent shell. Its original pipe is reserved for session control."""
    boundary_timeout = 10.0
    max_readers = 16

    def __init__(self, callback):
        self.callback = callback
        self.proc = None
        self._readers = set()
        self.write_lock = threading.Lock()
        self.lock = threading.RLock()
        self.reader_thread = None
        self.current_id = None
        self.current_output = []
        self.channel = None
        self.alive = False
        self.fault = None
        self.start()

    def emit(self, event, task=None):
        if task and task.generation:
            event = dict(event, generation=task.generation)
        self.callback(event)

    def start(self):
        self.protocol_nonce = secrets.token_hex(12)
        self.protocol = protocol_tokens(self.protocol_nonce)
        self.return_prefix = "__LOCALAI_" + self.protocol_nonce + "_RETURN__|"
        self.incomplete_prefix = "__LOCALAI_" + self.protocol_nonce + "_INCOMPLETE__|"
        self.idle_prefix = "__LOCALAI_" + self.protocol_nonce + "_IDLE__|"
        script = (BOOTSTRAP_PS.replace(DONE_PREFIX, self.protocol["done"])
                  .replace(ERROR_PREFIX, self.protocol["error"])
                  .replace(PROMPT_PREFIX, self.protocol["prompt"])
                  .replace(READY_PREFIX, self.protocol["ready"])
                  .replace("__LOCALAI_RETURN__|", self.return_prefix)
                  .replace("__LOCALAI_INCOMPLETE__|", self.incomplete_prefix)
                  .replace("__LOCALAI_IDLE__|", self.idle_prefix))
        exe = ps_executable()
        try:
            if not Path(exe).exists():
                raise FileNotFoundError("找不到 Windows PowerShell 5.1。")
            proc = subprocess.Popen(
                [exe, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-OutputFormat", "Text", "-Command", _bootstrap_argument(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as exc:
            self.alive = False
            self.emit({"type": "error", "text": f"PowerShell 启动失败：{exc}"})
            return False
        self.proc = proc
        self.alive = True
        self.reader_thread = threading.Thread(
            target=self._read_loop, args=(proc, self.protocol, self.return_prefix), daemon=True)
        self.reader_thread.start()
        threading.Thread(target=self._monitor, args=(proc,), daemon=True).start()
        return True

    def _write_line(self, line: str):
        with self.write_lock:
            if not self.proc or self.proc.poll() is not None or not self.proc.stdin:
                raise RuntimeError("PowerShell 会话未运行")
            self.proc.stdin.write((line + "\n").encode("utf-8"))
            self.proc.stdin.flush()

    def execute(self, task_id: str, code: str, generation=None):
        with self.lock:
            if self.channel is not None:
                raise RuntimeError("已有命令正在执行。")
            # Never close a live background writer's pipe behind its back.
            self._readers = {reader for reader in self._readers if reader.is_alive()}
            if len(self._readers) >= self.max_readers:
                raise RuntimeError("后台输出管道已达上限，请先结束后台进程后重试。")
            if not self.alive and self.proc and self.proc.poll() is None:
                self._retire(self.proc)
            if not self.alive and not self.start():
                raise RuntimeError("PowerShell 会话未能恢复。")
            proc = self.proc
            try:
                task = _TaskChannel(proc, task_id)
            except Exception:
                # A remote DuplicateHandle may already have succeeded.
                self.alive = False
                self._retire(proc)
                raise
            task.generation = generation
            self.channel = task
            self.current_id = task_id
            self.current_output = []
            self.fault = None
            task.reader = threading.Thread(target=self._read_task, args=(task, self.protocol), daemon=True)
            try:
                task.reader.start()
                self._readers.add(task.reader)
                target = base64.b64encode(task.target.encode()).decode("ascii")
                payload = base64.b64encode(code.encode("utf-8")).decode("ascii")
                self._write_line(f"EXEC|{task.wire_id}|{target}|{payload}")
            except Exception as exc:
                if not task.reader.ident:
                    task.stream.close()
                self._fail(proc, f"发送任务失败：{exc}", task)

    def send_input(self, text: str, mode: str = "readhost", generation=None):
        task = self.channel
        if not task or task.done is not None or task.generation != generation:
            raise RuntimeError("任务已结束。")
        if mode == "native":
            task.replies.write((text + "\n").encode())
            task.replies.flush()
        else:
            payload = base64.b64encode(text.encode()).decode()
            with self.lock:
                if self.channel is not task or task.done is not None:
                    raise RuntimeError("任务已结束。")
                self._write_line(f"INPUT|{task.wire_id}|{payload}")

    @staticmethod
    def _terminate_process_tree(proc):
        """Stop this session process and its descendants without touching unrelated processes."""
        if not proc or proc.poll() is not None:
            return
        tree_error = None
        if os.name == "nt":
            try:
                result = subprocess.run(
                    ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=10, creationflags=CREATE_NO_WINDOW
                )
                if result.returncode == 0:
                    proc.wait(timeout=3)
                    return
                tree_error = result.stderr.strip() or f"taskkill exit {result.returncode}"
            except (OSError, subprocess.SubprocessError) as exc:
                tree_error = str(exc)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
        if tree_error:
            raise RuntimeError(f"无法确认子进程树已停止：{tree_error}")

    def _detach(self):
        task = self.channel
        self.channel = self.current_id = None
        if task:
            task.release()
        return task

    def stop_and_restart(self, expected_id=None, generation=None):
        with self.lock:
            if expected_id is not None and (self.current_id != expected_id or
                    not self.channel or self.channel.generation != generation):
                return False
            old = self.proc
            self.alive = False
            task = self._detach()
            event = {"type": "reset", "id": task.id if task else None,
                     "text": "会话重启，变量和目录状态已清空。"}
            try:
                self._retire(old)
                # Finish replacing the host before a reset callback can submit B.
                if not self.start():
                    raise RuntimeError("新会话未启动。")
                ok = True
            except Exception as exc:
                ok = False
                event.update(type="capture_failed" if task else "error", text=f"停止或重启失败：{exc}")
                self.fault = (event["id"], event["text"])
        try:
            self.emit(event, task)
        except Exception as exc:
            self.fault = (event["id"], f"重启通知失败：{exc}")
        return ok

    def close(self):
        with self.lock:
            self.alive = False
            self._detach()
            self._retire(self.proc)

    def _retire(self, proc):
        if proc is not None:
            try:
                self._terminate_process_tree(proc)
            finally:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass

    def _fail(self, proc, message, expected=None):
        with self.lock:
            if self.proc is not proc or not self.alive:
                return
            if expected is not None and self.channel is not expected:
                return
            self.alive = False
            task = self._detach()
            task_id = task.id if task else None
            try:
                self._retire(proc)
            except Exception as exc:
                message += f"；清理失败：{exc}"
            self.fault = (task_id, message)
        try:
            self.emit({"type": "capture_failed" if task else "disconnected",
                       "id": task_id, "text": message}, task)
        except Exception as exc:
            self.fault = (task_id, f"{message}；故障通知失败：{exc}")

    def _monitor(self, proc):
        # A long-running or interactive task has NO execution deadline. Start
        # a deadline only after DONE, RETURN or re-entry into the idle loop.
        while self.alive and self.proc is proc:
            try:
                rc = proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                task = self.channel
                if not self.reader_thread.is_alive():
                    self._fail(proc, "会话读取线程意外退出。")
                elif (task and task.boundary and not task.dispatching
                      and time.monotonic() - task.boundary > self.boundary_timeout):
                    missing = ("DONE 和 RETURN" if task.done is None and not task.returned
                               else "DONE" if task.done is None else "RETURN")
                    self._fail(proc, f"任务缺少 {missing} 结束标记。", task)
                elif task and task.reader and task.reader.ident and not task.reader.is_alive() and task.done is None:
                    self._fail(proc, "任务读取线程意外退出。", task)
                continue
            self._fail(proc, f"PowerShell 意外退出，进程退出码 {rc}。")
            return

    def _boundary(self, task, done=None):
        with self.lock:
            if self.channel is not task:
                return
            if done is not None:
                if done["id"] != task.wire_id:
                    raise RuntimeError("DONE 任务标识不符。")
                task.done = dict(done, id=task.id)
            else:
                task.returned = True
                task.release()
            if task.done is None or not task.returned:
                task.boundary = task.boundary or time.monotonic()
                return
            if task.incomplete:
                task.done["output_complete"] = False
            self._detach()
        try:
            self.emit(task.done, task)
        except Exception as exc:
            message = f"DONE 派发失败：{exc}"
            self.fault = (task.id, message)
            try:
                self.emit({"type": "capture_failed", "id": task.id, "text": message}, task)
            except Exception as notify_exc:
                self.fault = (task.id, f"{message}；故障通知失败：{notify_exc}")

    def _read_loop(self, proc, tokens, return_prefix):
        try:
            for raw in proc.stdout:
                if self.proc is not proc or not self.alive:
                    return
                line = raw.decode("utf-8", "backslashreplace").rstrip("\r\n")
                if line == tokens["ready"]:
                    self.emit({"type": "ready", "epoch": tokens["ready"]})
                elif line.startswith(self.incomplete_prefix):
                    with self.lock:
                        task = self.channel
                        if task and task.proc is proc and line[len(self.incomplete_prefix):] == task.wire_id:
                            task.incomplete = True
                elif line.startswith(self.idle_prefix):
                    task = self.channel
                    if task and task.proc is proc and line[len(self.idle_prefix):] == task.wire_id:
                        with self.lock:
                            if self.channel is task and task.boundary is None:
                                task.boundary = time.monotonic()
                elif line.startswith(return_prefix):
                    task = self.channel
                    if task and task.proc is proc and line[len(return_prefix):] == task.wire_id:
                        self._boundary(task)
                elif line:
                    # Startup/host diagnostics have no task owner.
                    self.emit({"type": "session", "epoch": tokens["ready"], "text": line + "\n"})
            self._fail(proc, "PowerShell 会话输出管道意外关闭。")
        except Exception as exc:
            self._fail(proc, f"读取 PowerShell 会话失败：{exc}")
        finally:
            proc.stdout.close()

    def _read_task(self, task, tokens):
        snapshot = None
        offset = 0

        def deliver(event):
            nonlocal snapshot, offset
            if self.channel is not task or task.done is not None:
                return
            if event["type"] == "fallback":
                # Match each already-rendered message at most once. Do not
                # duplicate a normal live error or discard repeated records.
                if snapshot is None:
                    snapshot = "".join(self.current_output).replace("\r\n", "\n")
                summary = event["summary"].replace("\r\n", "\n")
                # Match rendered error lines (PS 5.1 and 7), never arbitrary
                # stdout, source excerpts or a substring of another message.
                if summary:
                    rendered = re.compile(
                        r"(?m)^(?:[ \t]*\|[ \t]|[^\n:]+ ?:[ \t])" + re.escape(summary) + r"(?=\n|$)")
                    found = rendered.search(snapshot, offset)
                    if found:
                        offset = found.end()
                        return
                event = {"type": "output", "text": "[错误] " + event["text"] + "\n"}
            if event["type"] == "done":
                snapshot = None
                self._boundary(task, event)
                return
            with self.lock:
                if self.channel is not task:
                    return
                if event["type"] == "output":
                    self.current_output.append(event["text"])
            task.dispatching = True
            try:
                self.emit(dict(event, id=task.id), task)
            finally:
                # A synchronous consumer (e.g. elevated TCP) can stall while
                # DONE is already buffered. Charge only idle reader time.
                with self.lock:
                    if task.boundary:
                        task.boundary = time.monotonic()
                    task.dispatching = False

        parser = _OutputParser(tokens, deliver)
        try:
            with task.stream:
                while data := task.stream.read1(16384):
                    if task.done is None and self.channel is task:
                        parser.feed(data)
                    # Keep draining inherited handles after DONE without parsing
                    # them. A background writer must not block or reach task B.
                if task.done is None and self.channel is task:
                    parser.feed(b"", final=True)
                    if task.done is None:
                        self._fail(task.proc, "任务输出管道关闭，未收到 DONE。", task)
        except Exception as exc:
            self._fail(task.proc, f"任务输出读取或派发失败：{exc}", task)


class AdminSessionClient:
    def __init__(self, sock: socket.socket, callback, reader=None):
        self.sock = sock
        self.generation = None
        self.callback = callback
        self.write_lock = threading.Lock()
        self.file = reader or sock.makefile("r", encoding="utf-8", errors="replace")
        self.alive = True
        self.current_id = None
        self.fault = None
        self.reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self.reader_thread.start()

    def send(self, payload: dict):
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self.write_lock:
            self.sock.sendall(data)

    def execute(self, task_id, code, generation=None):
        self.generation = generation or uuid.uuid4().hex
        self.current_id = task_id
        self.fault = None
        try:
            self.send({"type": "exec", "id": task_id, "code": code, "generation": self.generation})
        except OSError as exc:
            self.current_id = None
            self.fault = (task_id, f"管理员任务发送失败：{exc}")
            self.close()
            raise

    def send_input(self, text, mode="readhost", generation=None):
        if generation and generation != self.generation:
            raise RuntimeError("交互任务已过期。")
        self.send({"type": "input", "text": text, "mode": mode, "generation": self.generation})

    def stop_and_restart(self, expected_id=None, generation=None):
        if expected_id is not None and (self.current_id != expected_id or
                                        (generation and generation != self.generation)):
            return False
        self.send({"type": "stop", "id": expected_id, "generation": self.generation})
        return True

    def close(self):
        try:
            self.send({"type": "close"})
        except OSError:
            pass
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def _read_loop(self):
        message = "管理员会话已断开。"
        try:
            for line in self.file:
                obj = json.loads(line)
                if obj.get("type") == "event":
                    event = obj["event"]
                    if event.get("id") and event.get("generation") != self.generation:
                        continue
                    if (event.get("id") == self.current_id and event["type"] in
                            ("done", "reset", "capture_failed")):
                        self.current_id = None
                    self.callback(event)
        except Exception as exc:
            message = f"管理员会话读取或派发失败：{exc}"
        finally:
            self.alive = False
            task_id = self.current_id
            self.current_id = None
            self.fault = (task_id, message)
            self.file.close()
            self.sock.close()
            try:
                self.callback({"type": "disconnected", "id": task_id, "text": message, "generation": self.generation})
            except Exception as exc:
                self.fault = (task_id, f"{message}；断开通知失败：{exc}")


def elevated_helper(host: str, port: int, token: str):
    """Elevated helper: owns an elevated PowerShell process and bridges it over loopback TCP."""
    sock = socket.create_connection((host, port), timeout=30)
    sock.settimeout(None)
    reader = sock.makefile("r", encoding="utf-8", errors="replace")
    write_lock = threading.Lock()

    def send(obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with write_lock:
            try:
                sock.sendall(data)
            except OSError:
                # Wake the helper's input loop if the client cannot receive
                # terminal events. Its finally block retires this host.
                sock.shutdown(socket.SHUT_RDWR)
                raise

    send({"type": "auth", "token": token})
    ack = reader.readline()
    if not ack:
        return
    try:
        if not json.loads(ack).get("ok"):
            return
    except Exception:
        return

    session = PowerShellSession(lambda event: send({"type": "event", "event": event}))
    try:
        for line in reader:
            if not line:
                break
            msg = json.loads(line)
            kind = msg.get("type")
            try:
                if kind == "exec":
                    session.execute(str(msg.get("id", "")), str(msg.get("code", "")), msg.get("generation"))
                elif kind == "input":
                    session.send_input(str(msg.get("text", "")), str(msg.get("mode", "readhost")), msg.get("generation"))
                elif kind == "stop":
                    session.stop_and_restart(msg.get("id"), msg.get("generation"))
                elif kind == "close":
                    break
            except Exception as exc:
                send({"type": "event", "event": {"type": "capture_failed",
                      "id": msg.get("id") or session.current_id, "generation": msg.get("generation"), "text": str(exc)}})
    finally:
        session.close()
        reader.close()
        sock.close()


class LocalAIStudio(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("1240x820")
        self.minsize(1000, 680)
        self.configure(bg="#f3f5f7")
        self.cfg = load_config()
        directory_errors = ensure_dirs(self.cfg)
        if directory_errors:
            messagebox.showwarning("数据目录不可用", "部分数据目录无法创建或访问：\\n\\n" + "\\n".join(directory_errors))
        self.normal_session = None
        self.admin_session = None
        self.active_session = "normal"
        self.admin_listener = None
        self.admin_listener_thread = None
        self.admin_waiting = False
        self.current_task = None
        self._session_keys = {}
        self._pending_delivery = {}
        self._task_owner = None
        self.last_output_complete = None
        self.current_output = []
        self.last_result = ""
        self.prompt_mode = None
        self.prompt_secure = False
        self.prompt_var = tk.StringVar()
        self.status_var = tk.StringVar(value="正在启动普通 PowerShell 会话…")
        self.page_frames = {}
        self.nav_buttons = {}
        self._setup_style()
        self._build_shell()
        self.show_page("overview")
        # Only the Tk owner thread registers timers. Workers enqueue Python data.
        self.pending = queue.Queue()
        self.after(15, self._drain_ui)
        self.normal_session = PowerShellSession(self._session_callback("normal"))
        self.after(250, self.refresh_environment)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#f3f5f7")
        style.configure("Card.TFrame", background="#ffffff", relief="flat")
        style.configure("TLabel", background="#f3f5f7", foreground="#202833", font=("Microsoft YaHei UI", 10))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 21, "bold"), foreground="#17212f")
        style.configure("Sub.TLabel", foreground="#687385", font=("Microsoft YaHei UI", 10))
        style.configure("CardTitle.TLabel", background="#ffffff", font=("Microsoft YaHei UI", 11, "bold"), foreground="#263445")
        style.configure("Status.TLabel", background="#ffffff", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(12, 8))
        style.configure("Accent.TButton", background="#16b8a6", foreground="#ffffff", borderwidth=0)
        style.map("Accent.TButton", background=[("active", "#109c8e"), ("disabled", "#a8d9d3")])
        style.configure("Danger.TButton", background="#b94755", foreground="#ffffff", borderwidth=0)
        style.map("Danger.TButton", background=[("active", "#9d3542")])
        style.configure("Nav.TButton", background="#ffffff", foreground="#334155", anchor="w", padding=(16, 12), borderwidth=0)
        style.map("Nav.TButton", background=[("active", "#e8f4f3")])
        style.configure("Treeview", rowheight=30, font=("Microsoft YaHei UI", 9), background="#ffffff", fieldbackground="#ffffff")
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

    def _build_shell(self):
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        side = tk.Frame(self, bg="#ffffff", width=205)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)
        tk.Label(side, text="LOCAL AI", bg="#ffffff", fg="#152536", font=("Microsoft YaHei UI", 21, "bold")).pack(anchor="w", padx=22, pady=(28, 0))
        tk.Label(side, text="STUDIO", bg="#ffffff", fg="#16a99a", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", padx=24, pady=(0, 4))
        tk.Label(side, text="ChatGPT 本地执行终端", bg="#ffffff", fg="#7a8492", font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=24, pady=(0, 28))
        navs = [("overview", "检查总览"), ("task", "任务中心"), ("history", "历史记录"), ("settings", "设置"), ("help", "使用说明")]
        for key, label in navs:
            btn = ttk.Button(side, text=label, style="Nav.TButton", command=lambda k=key: self.show_page(k))
            btn.pack(fill="x", padx=12, pady=4)
            self.nav_buttons[key] = btn
        tk.Label(side, text=f"版本 {APP_VERSION}\nChatGPT → 本地终端", bg="#ffffff", fg="#8b95a3", justify="left", font=("Microsoft YaHei UI", 8)).pack(side="bottom", anchor="w", padx=22, pady=18)
        self.main = tk.Frame(self, bg="#f3f5f7")
        self.main.grid(row=0, column=1, sticky="nsew", padx=24, pady=22)
        self.main.rowconfigure(0, weight=1)
        self.main.columnconfigure(0, weight=1)
        self._build_overview()
        self._build_task()
        self._build_history()
        self._build_settings()
        self._build_help()

    def _page(self, key):
        frame = tk.Frame(self.main, bg="#f3f5f7")
        frame.grid(row=0, column=0, sticky="nsew")
        frame.grid_remove()
        self.page_frames[key] = frame
        return frame

    def _header(self, parent, title, subtitle=""):
        tk.Label(parent, text=title, bg="#f3f5f7", fg="#17212f", font=("Microsoft YaHei UI", 22, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(parent, text=subtitle, bg="#f3f5f7", fg="#718096", font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(5, 18))
        else:
            tk.Frame(parent, bg="#f3f5f7", height=18).pack()

    def show_page(self, key):
        for frame in self.page_frames.values():
            frame.grid_remove()
        self.page_frames[key].grid()
        for k, btn in self.nav_buttons.items():
            btn.configure(style="Accent.TButton" if k == key else "Nav.TButton")
        if key == "history":
            self.refresh_history()
        if key == "settings":
            self._load_settings_fields()

    def _card(self, parent, title, detail=""):
        frame = ttk.Frame(parent, style="Card.TFrame", padding=16)
        ttk.Label(frame, text=title, style="CardTitle.TLabel").pack(anchor="w")
        detail_label = ttk.Label(frame, text=detail, background="#ffffff", foreground="#687385", wraplength=330, justify="left")
        detail_label.pack(anchor="w", pady=(9, 0))
        return frame, detail_label

    def _build_overview(self):
        f = self._page("overview")
        self._header(f, "检查总览", "查看本地软件连接状态与项目目录。")
        top = tk.Frame(f, bg="#f3f5f7")
        top.pack(fill="x")
        self.env_cards = {}
        for key, title in (("blender", "Blender"), ("comfy", "ComfyUI"), ("ffmpeg", "FFmpeg")):
            card, detail = self._card(top, title, "尚未检查")
            card.pack(side="left", fill="both", expand=True, padx=(0, 12), pady=(0, 12))
            self.env_cards[key] = (card, detail)
        actions = tk.Frame(f, bg="#f3f5f7")
        actions.pack(fill="x", pady=(2, 18))
        ttk.Button(actions, text="刷新环境状态", style="Accent.TButton", command=self.refresh_environment).pack(side="left")
        ttk.Button(actions, text="打开项目目录", command=lambda: self.open_folder("projects_dir")).pack(side="left", padx=8)
        ttk.Button(actions, text="打开输出目录", command=lambda: self.open_folder("outputs_dir")).pack(side="left")
        ttk.Button(actions, text="打开报告目录", command=lambda: self.open_folder("reports_dir")).pack(side="left", padx=8)
        tk.Label(f, text="项目文件夹", bg="#f3f5f7", fg="#263445", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", pady=(12, 8))
        self.folder_rows = tk.Frame(f, bg="#ffffff", padx=16, pady=10)
        self.folder_rows.pack(fill="x")
        for idx, (key, label) in enumerate((("projects_dir", "项目文件夹"), ("outputs_dir", "输出文件夹"), ("reports_dir", "记录文件夹"), ("assets_dir", "素材文件夹"))):
            row = tk.Frame(self.folder_rows, bg="#ffffff")
            row.pack(fill="x", pady=7)
            tk.Label(row, text=label, bg="#ffffff", width=14, anchor="w", font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
            path_lbl = tk.Label(row, text=self.cfg.get(key, ""), bg="#ffffff", fg="#667085", anchor="w")
            path_lbl.pack(side="left", fill="x", expand=True, padx=8)
            ttk.Button(row, text="打开文件夹", command=lambda k=key: self.open_folder(k)).pack(side="right")
            setattr(self, f"folder_label_{key}", path_lbl)

    def _build_task(self):
        f = self._page("task")
        self._header(f, "任务中心", "把 ChatGPT 生成的代码粘贴到这里执行，再复制结果返回聊天。")

        # Session and permission controls stay together above the two work areas.
        toolbar = tk.Frame(f, bg="#f3f5f7")
        toolbar.pack(fill="x", pady=(0, 12))
        tk.Label(toolbar, text="当前终端", bg="#f3f5f7", fg="#526071").pack(side="left", padx=(0, 8))
        self.session_var = tk.StringVar(value="普通权限")
        self.session_combo = ttk.Combobox(
            toolbar, textvariable=self.session_var,
            values=["普通权限", "管理员权限"], state="readonly", width=12
        )
        self.session_combo.pack(side="left")
        self.session_combo.bind("<<ComboboxSelected>>", self._switch_session)
        self.session_status = tk.Label(toolbar, text="普通会话启动中", bg="#f3f5f7", fg="#159b79")
        self.session_status.pack(side="left", padx=12)
        ttk.Button(toolbar, text="获取管理员权限", command=self.request_admin).pack(side="right")

        # Both work areas use the same light surface and typography.
        body = tk.Frame(f, bg="#f3f5f7")
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, uniform="workarea")
        body.columnconfigure(1, weight=1, uniform="workarea")
        body.rowconfigure(1, weight=1)

        tk.Label(body, text="输入", bg="#f3f5f7", fg="#263445",
                 font=("Microsoft YaHei UI", 11, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 7)
        )
        tk.Label(body, text="输出", bg="#f3f5f7", fg="#263445",
                 font=("Microsoft YaHei UI", 11, "bold")).grid(
            row=0, column=1, sticky="w", padx=(12, 0), pady=(0, 7)
        )

        left = tk.Frame(body, bg="#ffffff", padx=10, pady=10,
                        highlightthickness=1, highlightbackground="#dce3eb")
        right = tk.Frame(body, bg="#ffffff", padx=10, pady=10,
                         highlightthickness=1, highlightbackground="#dce3eb")
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        right.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)

        self.input_text = tk.Text(
            left, wrap="word", undo=True, font=("Consolas", 10),
            bg="#ffffff", fg="#202b3a", insertbackground="#202b3a",
            selectbackground="#bfe9e3", selectforeground="#17212f",
            relief="flat", padx=10, pady=10, borderwidth=0
        )
        self.input_text.grid(row=0, column=0, sticky="nsew")
        in_scroll = ttk.Scrollbar(left, orient="vertical", command=self.input_text.yview)
        in_scroll.grid(row=0, column=1, sticky="ns")
        self.input_text.configure(yscrollcommand=in_scroll.set)
        self.input_text.bind("<Button-3>", self._right_click_paste)
        self.input_text.bind("<Return>", self._input_return)
        self.input_text.bind("<Control-Return>", self._input_run)
        self.input_text.bind("<Shift-Return>", self._input_newline)
        self.input_text.bind("<Control-v>", self._paste_shortcut)
        self.input_text.bind("<Control-V>", self._paste_shortcut)
        self.input_text.bind("<Shift-Insert>", self._paste_shortcut)

        self.output_text = tk.Text(
            right, wrap="word", state="disabled", font=("Consolas", 10),
            bg="#ffffff", fg="#202b3a", insertbackground="#202b3a",
            selectbackground="#bfe9e3", selectforeground="#17212f",
            relief="flat", padx=10, pady=10, borderwidth=0
        )
        self._init_screen()
        self.output_text.grid(row=0, column=0, sticky="nsew")
        out_scroll = ttk.Scrollbar(right, orient="vertical", command=self.output_text.yview)
        out_scroll.grid(row=0, column=1, sticky="ns")
        self.output_text.configure(yscrollcommand=out_scroll.set)

        # Interactive Read-Host prompts appear inside the output panel, above its actions.
        self.prompt_frame = tk.Frame(right, bg="#edf8f6", padx=10, pady=8)
        self.prompt_label = tk.Label(
            self.prompt_frame, textvariable=self.prompt_var,
            bg="#edf8f6", fg="#176d63", anchor="w", justify="left"
        )
        self.prompt_label.pack(side="left")
        self.prompt_entry = tk.Entry(
            self.prompt_frame, font=("Microsoft YaHei UI", 10),
            relief="solid", bd=1, bg="#ffffff"
        )
        self.prompt_entry.pack(side="left", fill="x", expand=True, padx=10)
        self.prompt_entry.bind("<Return>", self._send_prompt)
        self.prompt_send = ttk.Button(
            self.prompt_frame, text="发送", style="Accent.TButton", command=self._send_prompt
        )
        self.prompt_send.pack(side="right")
        self.prompt_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.prompt_frame.grid_remove()

        # Each button is placed under the panel it controls.
        input_actions = tk.Frame(left, bg="#ffffff")
        input_actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.paste_button = ttk.Button(
            input_actions, text="粘贴", command=self._paste_from_button, takefocus=False
        )
        self.paste_button.pack(side="left")
        self.run_button = ttk.Button(
            input_actions, text="▶ 执行", style="Accent.TButton", command=self.run_command
        )
        self.run_button.pack(side="left", padx=8)
        self.clear_input_button = ttk.Button(
            input_actions, text="清空", command=self.clear_input
        )
        self.clear_input_button.pack(side="left")

        output_actions = tk.Frame(right, bg="#ffffff")
        output_actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        # Keep status above the four essential actions; selection copy is automatic.
        status_row = tk.Frame(output_actions, bg="#ffffff")
        status_row.pack(fill="x", pady=(0, 5))
        self.task_status = tk.Label(status_row, text="就绪", bg="#ffffff", fg="#718096")
        self.task_status.pack(side="right")

        action_row = tk.Frame(output_actions, bg="#ffffff")
        action_row.pack(fill="x")
        for column, weight in enumerate((6, 6, 4, 7)):
            action_row.grid_columnconfigure(column, weight=weight, uniform="output_actions")
        ttk.Button(action_row, text="复制本次结果", command=self.copy_current_result).grid(
            row=0, column=0, sticky="ew", padx=(0, 3)
        )
        ttk.Button(action_row, text="复制全部输出", command=self.copy_result).grid(
            row=0, column=1, sticky="ew", padx=3
        )
        ttk.Button(action_row, text="清空输出", command=self.clear_output).grid(
            row=0, column=2, sticky="ew", padx=3
        )
        self.stop_button = ttk.Button(
            action_row, text="停止并重启会话", style="Danger.TButton", command=self.stop_session
        )
        self.stop_button.grid(row=0, column=3, sticky="ew", padx=(3, 0))

        # Output is read-only: selection copies, keyboard copy works, and right-click is untouched.
        self.output_text.bind("<ButtonRelease-1>", self._output_selection_released, add="+")
        self.output_text.bind("<Control-c>", self._copy_output_shortcut)
        self.output_text.bind("<Control-C>", self._copy_output_shortcut)
        self.output_text.bind("<Control-a>", self._select_all_output)
        self.output_text.bind("<Control-A>", self._select_all_output)
        # Input keeps terminal-style paste behavior and explicit selection copy.
        self.input_text.bind("<Control-c>", self._copy_input_shortcut)
        self.input_text.bind("<Control-C>", self._copy_input_shortcut)
        self.input_text.bind("<Control-a>", self._select_all_input)
        self.input_text.bind("<Control-A>", self._select_all_input)

        tk.Label(
            f, text="输入区：鼠标右键粘贴；输出区：鼠标左键拖选后自动复制",
            bg="#f3f5f7", fg="#7b8794", font=("Microsoft YaHei UI", 9)
        ).pack(anchor="w", pady=(10, 0))

    def _build_history(self):
        f = self._page("history")
        self._header(f, "历史记录", "查看历史执行记录，复制内容或打开记录文件夹。")
        bar = tk.Frame(f, bg="#f3f5f7")
        bar.pack(fill="x", pady=(0, 12))
        ttk.Button(bar, text="刷新记录", style="Accent.TButton", command=self.refresh_history).pack(side="left")
        ttk.Button(bar, text="打开记录文件夹", command=lambda: self.open_folder("reports_dir")).pack(side="left", padx=8)
        ttk.Button(bar, text="复制选中记录", command=self.copy_selected_report).pack(side="left")
        self.save_reports_var = tk.BooleanVar(value=self.cfg.get("save_history_reports", True))
        ttk.Checkbutton(bar, text="保存执行历史", variable=self.save_reports_var, command=self._toggle_history_saving).pack(side="right")
        cols = ("time", "session", "command", "status")
        self.history_tree = ttk.Treeview(f, columns=cols, show="headings", selectmode="browse")
        self.history_tree.heading("time", text="时间")
        self.history_tree.heading("session", text="终端")
        self.history_tree.heading("command", text="命令摘要")
        self.history_tree.heading("status", text="结果")
        self.history_tree.column("time", width=175, anchor="w")
        self.history_tree.column("session", width=100, anchor="center")
        self.history_tree.column("command", width=600, anchor="w")
        self.history_tree.column("status", width=100, anchor="center")
        self.history_tree.pack(fill="both", expand=True)
        self.history_tree.bind("<Double-1>", lambda _e: self.copy_selected_report())
        self.history_map = {}

    def _build_settings(self):
        f = self._page("settings")
        self._header(f, "设置", "配置本地软件路径和项目目录。")
        self.settings_vars = {}
        rows = [
            ("blender_path", "Blender 可执行文件", "file"),
            ("ffmpeg_path", "FFmpeg 可执行文件", "file"),
            ("comfy_url", "ComfyUI API 地址", "text"),
            ("projects_dir", "项目文件夹", "dir"),
            ("outputs_dir", "输出文件夹", "dir"),
            ("reports_dir", "记录文件夹", "dir"),
            ("assets_dir", "素材文件夹", "dir"),
        ]
        panel = tk.Frame(f, bg="#ffffff", padx=20, pady=20)
        panel.pack(fill="x")
        for i, (key, label, kind) in enumerate(rows):
            tk.Label(panel, text=label, bg="#ffffff", fg="#263445", width=20, anchor="w", font=("Microsoft YaHei UI", 10, "bold")).grid(row=i, column=0, sticky="w", pady=10)
            var = tk.StringVar(value=self.cfg.get(key, ""))
            self.settings_vars[key] = var
            entry = ttk.Entry(panel, textvariable=var)
            entry.grid(row=i, column=1, sticky="ew", padx=12, pady=8)
            if kind in ("file", "dir"):
                ttk.Button(panel, text="浏览", command=lambda k=key, t=kind: self._browse_setting(k, t)).grid(row=i, column=2, pady=8)
        panel.columnconfigure(1, weight=1)
        buttons = tk.Frame(f, bg="#f3f5f7")
        buttons.pack(fill="x", pady=14)
        ttk.Button(buttons, text="保存设置", style="Accent.TButton", command=self.save_settings).pack(side="left")
        ttk.Button(buttons, text="恢复默认路径", command=self.reset_settings).pack(side="left", padx=8)

    def _build_help(self):
        f = self._page("help")
        self._header(f, "使用说明", "只保留日常使用需要的操作。")
        content = tk.Frame(f, bg="#ffffff", padx=22, pady=22)
        content.pack(fill="both", expand=True)
        help_text = (
            "基本流程\n"
            "1. 在 ChatGPT 普通聊天中复制需要执行的 PowerShell 代码。\n"
            "2. 回到任务中心，点击“粘贴”按钮、在输入框右键粘贴，或按 Ctrl+V。\n"
            "3. 按 Enter 执行；需要多行编辑时按 Shift+Enter 换行。\n"
            "4. 执行结果显示在右侧，点击“复制本次结果”返回 ChatGPT。\n\n"
            "持续会话\n"
            "普通 PowerShell 会话会一直保持，变量、函数和当前目录可以跨命令使用。\n"
            "点击“停止并重启会话”会中断当前命令，并重启会话；变量和目录状态会丢失。\n\n"
            "交互输入\n"
            "脚本执行到 Read-Host 时，下方会出现输入框。输入后按 Enter 或点击发送继续执行。\n"
            "Read-Host -AsSecureString 的输入会隐藏显示；交互输入不会写入历史记录。\n\n"
            "管理员权限\n"
            "点击“获取管理员权限”，在 Windows UAC 窗口确认后即可切换到管理员终端。\n"
            "普通和管理员终端是两个独立会话，变量和工作目录互不共享。\n\n"
            "数据与配置\n"
            "项目、输出、报告、素材和 config.json 均保存在程序同级的 Local-AI-Studio-Data 文件夹。移动或备份时请整体保留该文件夹。\n\n"
            "注意\n"
            "本软件会执行你粘贴的本地命令。执行前请先在 ChatGPT 中确认命令内容，尤其是删除、覆盖、系统设置等操作。"
        )
        tk.Label(content, text=help_text, bg="#ffffff", fg="#344054", justify="left", anchor="nw", font=("Microsoft YaHei UI", 10), wraplength=850).pack(fill="both", expand=True)

    def _load_settings_fields(self):
        for key, var in getattr(self, "settings_vars", {}).items():
            var.set(self.cfg.get(key, ""))

    def _browse_setting(self, key, kind):
        if kind == "file":
            path = filedialog.askopenfilename(title="选择可执行文件", filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")])
        else:
            path = filedialog.askdirectory(title="选择文件夹")
        if path:
            self.settings_vars[key].set(path)

    def save_settings(self):
        candidate = dict(self.cfg)
        for key, var in self.settings_vars.items():
            candidate[key] = var.get().strip()
        data_parent = Path(candidate.get("projects_dir") or default_data_dir()).parent
        candidate["data_dir"] = str(data_parent)
        directory_errors = ensure_dirs(candidate)
        if directory_errors:
            messagebox.showerror("目录设置无效", "以下目录无法创建或访问，请检查路径和权限：\n\n" + "\n".join(directory_errors))
            return
        try:
            save_config(candidate)
        except Exception as exc:
            messagebox.showerror("设置保存失败", f"无法写入配置文件：{exc}")
            return
        self.cfg = candidate
        for key in ("projects_dir", "outputs_dir", "reports_dir", "assets_dir"):
            label = getattr(self, f"folder_label_{key}", None)
            if label:
                label.configure(text=self.cfg.get(key, ""))
        messagebox.showinfo("设置已保存", "本地路径设置已保存。")

    def reset_settings(self):
        if not messagebox.askyesno("恢复默认路径", "确定恢复默认软件路径和目录吗？"):
            return
        candidate = default_config()
        directory_errors = ensure_dirs(candidate)
        if directory_errors:
            messagebox.showerror("默认目录不可用", "无法创建默认目录：\n\n" + "\n".join(directory_errors))
            return
        try:
            save_config(candidate)
        except Exception as exc:
            messagebox.showerror("设置保存失败", f"无法写入配置文件：{exc}")
            return
        self.cfg = candidate
        self._load_settings_fields()

    def open_folder(self, key):
        try:
            path = Path(self.cfg.get(key, ""))
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", f"目录不可用：{exc}")

    def refresh_environment(self):
        for _key, (_card, detail) in self.env_cards.items():
            detail.configure(text="正在检查…")
        threading.Thread(target=self._environment_worker, daemon=True).start()

    def _environment_worker(self):
        results = {}
        # Blender
        blender = self.cfg.get("blender_path", "")
        if blender and Path(blender).exists():
            try:
                expr = "import bpy; print('LOCALAI_BLENDER=' + bpy.app.version_string)"
                p = subprocess.run([blender, "--background", "--python-expr", expr], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=18, creationflags=CREATE_NO_WINDOW)
                match = re.search(r"LOCALAI_BLENDER=([^\r\n]+)", (p.stdout or "") + (p.stderr or ""))
                if p.returncode == 0 and match:
                    results["blender"] = ("已连接", f"版本 {match.group(1)}\n{blender}", True)
                else:
                    results["blender"] = ("路径存在，检查失败", blender, False)
            except Exception as exc:
                results["blender"] = ("检查失败", str(exc), False)
        else:
            results["blender"] = ("未配置", "请在设置中选择 blender.exe", False)
        # ComfyUI
        url = (self.cfg.get("comfy_url") or "http://127.0.0.1:8188").rstrip("/") + "/system_stats"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LocalAIStudio/1.0"})
            with urllib.request.urlopen(req, timeout=3) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
            devices = data.get("devices") or []
            if devices:
                d = devices[0]
                name = d.get("name", "GPU")
                total = d.get("vram_total", 0)
                free = d.get("vram_free", 0)
                detail = f"{name}\n显存 {free / (1024**3):.1f}/{total / (1024**3):.1f} GiB 可用/总量" if total else name
            else:
                detail = "API 已响应，未返回 GPU 信息"
            results["comfy"] = ("已连接", detail, True)
        except Exception:
            results["comfy"] = ("未连接", f"无法访问 {url}", False)
        # FFmpeg
        ffmpeg = self.cfg.get("ffmpeg_path", "")
        if not ffmpeg:
            ffmpeg = shutil.which("ffmpeg.exe") or shutil.which("ffmpeg") or ""
        if ffmpeg and Path(ffmpeg).exists():
            try:
                p = subprocess.run([ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=CREATE_NO_WINDOW)
                version = (p.stdout or p.stderr).splitlines()[0]
                results["ffmpeg"] = ("已连接" if p.returncode == 0 else "检查失败", version, p.returncode == 0)
            except Exception as exc:
                results["ffmpeg"] = ("检查失败", str(exc), False)
        else:
            results["ffmpeg"] = ("未配置", "请在设置中选择 ffmpeg.exe", False)
        self.pending.put((self._apply_environment, (results,)))

    def _apply_environment(self, results):
        for key, (status, detail, ok) in results.items():
            card, label = self.env_cards[key]
            label.configure(text=f"● {status}\n{detail}", foreground="#159b79" if ok else "#bd6b35")

    def _switch_session(self, _event=None):
        selected = self.session_var.get()
        if selected == "管理员权限":
            if self.admin_session and getattr(self.admin_session, "alive", False):
                self.active_session = "admin"
                self.session_status.configure(text="管理员会话已连接", fg="#159b79")
            else:
                self.session_var.set("普通权限")
                self.active_session = "normal"
                messagebox.showinfo("管理员会话尚未连接", "请先点击“获取管理员权限”。")
        else:
            self.active_session = "normal"
            self.session_status.configure(text="普通权限会话", fg="#159b79")

    def request_admin(self):
        if self.admin_waiting:
            return
        if self.admin_session and self.admin_session.alive:
            self.session_var.set("管理员权限")
            self.active_session = "admin"
            self.session_status.configure(text="管理员会话已连接", fg="#159b79")
            return
        self.admin_waiting = True
        self.session_status.configure(text="等待 UAC 授权…", fg="#b7791f")
        threading.Thread(target=self._start_admin_listener, daemon=True).start()

    def _start_admin_listener(self):
        server = None
        client = None
        connected = False
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            server.settimeout(65)
            host, port = server.getsockname()
            token = secrets.token_urlsafe(32)
            self.admin_listener = server
            script = str(Path(__file__).resolve())
            params = '"' + script + '" --elevated-helper --host 127.0.0.1 --port ' + str(port) + ' --token "' + token + '"'
            shell32 = ctypes.windll.shell32
            shell32.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
            shell32.ShellExecuteW.restype = ctypes.c_void_p
            result = shell32.ShellExecuteW(None, "runas", sys.executable, params, str(Path(script).parent), 0)
            if result is None or result <= 32:
                raise RuntimeError("UAC 授权已取消或管理员进程无法启动。")
            client, _addr = server.accept()
            client.settimeout(10)
            reader = client.makefile("r", encoding="utf-8", errors="replace")
            first = reader.readline()
            if not first:
                raise RuntimeError("管理员进程未完成连接。")
            msg = json.loads(first)
            if msg.get("type") != "auth" or not secrets.compare_digest(str(msg.get("token", "")), token):
                raise RuntimeError("管理员会话身份验证失败。")
            client.sendall((json.dumps({"ok": True}) + "\n").encode("utf-8"))
            client.settimeout(None)
            connected = True
            self.pending.put((self._admin_connected, (client, reader)))
        except Exception as exc:
            self.pending.put((self._admin_failed, (str(exc),)))
        finally:
            if server:
                try:
                    server.close()
                except Exception:
                    pass
            if client and not connected:
                try:
                    client.close()
                except Exception:
                    pass
            self.admin_listener = None

    def _admin_connected(self, client, reader):
        self.admin_waiting = False
        self.admin_session = AdminSessionClient(client, self._session_callback("admin"), reader=reader)
        self.session_var.set("管理员权限")
        self.active_session = "admin"
        self.session_status.configure(text="管理员会话已连接", fg="#159b79")
        self._append_output("\n[管理员会话已连接]\n")

    def _admin_failed(self, error):
        self.admin_waiting = False
        self.session_status.configure(text="普通权限会话", fg="#159b79")
        messagebox.showwarning("管理员权限未开启", error)

    def _drain_ui(self):
        deadline = time.perf_counter() + 0.008
        try:
            for _ in range(64):
                try:
                    fn, args = self.pending.get_nowait()
                except queue.Empty:
                    break
                fn(*args)
                if time.perf_counter() >= deadline:
                    break
        finally:
            self.after(15 if self.pending.empty() else 1, self._drain_ui)

    def _session_callback(self, which):
        # A replacement connection can have callbacks pending in Tk from its predecessor.
        key = object()
        self._session_keys[which] = key
        # A lingering reader must not keep the Tk interpreter alive until
        # destruction on the reader thread.
        owner = weakref.ref(self)

        def post(event):
            app = owner()
            if app is not None:
                app._session_event(which, event, key)
        return post

    def _session_event(self, which, event, key):
        if self._session_keys.get(which) is not key:
            return
        if event["type"] in ("output", "prompt", "done", "capture_failed") and not event.get("id"):
            raise RuntimeError("任务事件缺少所属任务标识。")
        # A queued callback belongs to the task that was active at enqueue time.
        pending = self._pending_delivery
        receipt = object()
        task = self.current_task
        if task and task["session"] == which and task["id"] == event.get("id"):
            if task.get("generation") and task["generation"] != event.get("generation"):
                return
            pending[receipt] = time.monotonic()

        def dispatch():
            pending.pop(receipt, None)
            if self._session_keys.get(which) is not key:
                return
            if which == "normal" and "epoch" in event:
                if self.normal_session.protocol["ready"] != event["epoch"]:
                    return
            try:
                if task and self.current_task is task and event["type"] == "done" and pending:
                    if task["session"] == which and task["id"] == event["id"]:
                        raise RuntimeError("结束前有输出事件未送达。")
                self._handle_session_event(which, event)
            except Exception as exc:
                if task and self.current_task is task and task["session"] == which and task["id"] == event.get("id"):
                    self._delivery_failed(f"输出事件处理失败：{exc}")
                else:
                    raise
        self.pending.put((dispatch, ()))

    def _delivery_failed(self, reason):
        task_id = self.current_task["id"]
        owner = self._task_owner
        if owner and owner.current_id == task_id:
            try:
                generation = self.current_task.get("generation")
                if generation:
                    owner.stop_and_restart(task_id, generation)
                else:
                    owner.stop_and_restart(task_id)
            except Exception as exc:
                reason += f"；重启失败：{exc}"
        self._finish_task(None, forced=True, diagnostic=reason)

    def _watch_task(self, task_id, ended_at=None, generation=None):
        """Main-thread safety net if the reader or its terminal callback fails."""
        task = self.current_task
        if not task or task["id"] != task_id or (generation and task.get("generation") != generation):
            return
        # Rendering backlog is not evidence of missing events.
        if not self.pending.empty():
            self.after(250, self._watch_task, task_id, None, generation)
            return
        owner = self._task_owner
        fault = owner.fault
        if fault and fault[0] == task_id:
            self._finish_task(None, forced=True, diagnostic=fault[1])
            return
        oldest = next(iter(self._pending_delivery.values()), None)
        if oldest is not None and time.monotonic() - oldest > 10:
            self._delivery_failed("输出或输入提示事件未送达。")
            return
        if not owner.alive or owner.current_id != task_id:
            # A terminal callback may already be scheduled. Do not infer success
            # from the process state if the UI never received that callback.
            if ended_at is None:
                ended_at = time.monotonic()
            elif time.monotonic() - ended_at >= 2:
                self._finish_task(None, forced=True, diagnostic="任务结束事件未送达。")
                return
        self.after(250, self._watch_task, task_id, ended_at, generation)

    def _handle_session_event(self, which, event):
        etype = event.get("type")
        task = self.current_task
        # Transport events have a mandatory task ID. The raw parser can also
        # be consumed synchronously without transport metadata.
        matches = bool(task and task["session"] == which and task["id"] == event.get("id")
                       and (not task.get("generation") or task["generation"] == event.get("generation")))
        if etype == "output" and "id" not in event:
            matches = bool(task and task["session"] == which and not vars(self).get("_task_owner"))
        if etype in ("output", "prompt", "done", "reset", "capture_failed") and not matches:
            return
        if etype == "ready":
            if which == "normal" and self.active_session == "normal":
                self.session_status.configure(text="普通权限会话已连接", fg="#159b79")
        elif etype == "output":
            text = event.get("text", "")
            self.current_output.append(text)
            self._append_output(text.replace("\r\n", "\n"))
        elif etype == "prompt":
            self._show_prompt(event.get("prompt", "请输入内容："), bool(event.get("secure")), event.get("mode", "readhost"))
        elif etype == "done":
            if event.get("output_complete", True):
                self._finish_task(int(event["exit_code"]))
            else:
                self._finish_task(int(event["exit_code"]), forced=True,
                                  diagnostic="后台活动导致输入或输出被隔离，无法确认结果完整。")
        elif etype == "reset":
            self._finish_task(130, forced=True, diagnostic=event["text"], stopped=True)
        elif etype == "capture_failed":
            self._finish_task(None, forced=True, diagnostic=event["text"])
        elif etype == "disconnected":
            if matches:
                self._finish_task(None, forced=True, diagnostic=event["text"])
            self._append_output("\n[会话断开] " + event.get("text", "") + "\n")
            if which == "admin":
                self.admin_session = None
                self.active_session = "normal"
                self.session_var.set("普通权限")
                self.session_status.configure(text="管理员会话已断开", fg="#b7791f")
        elif etype in ("error", "session"):
            self._append_output("\n[会话] " + event.get("text", "") + "\n")

    def _current_session(self):
        if self.active_session == "admin":
            return self.admin_session
        return self.normal_session

    def run_command(self):
        if self.current_task:
            return
        code = self.input_text.get("1.0", "end-1c").strip()
        if not code:
            return
        session = self._current_session()
        if not session or (self.active_session == "admin" and not session.alive):
            messagebox.showwarning("终端未就绪", "当前 PowerShell 会话尚未连接，请稍后重试或重新启动软件。")
            return
        task_id = uuid.uuid4().hex[:12]
        generation = uuid.uuid4().hex
        self._task_owner = session
        self._pending_delivery = {}
        self.current_task = {
            "id": task_id,
            "generation": generation,
            "session": self.active_session,
            "session_label": "管理员权限" if self.active_session == "admin" else "普通权限",
            "command": code,
            "start": datetime.now().astimezone().isoformat(timespec="seconds"),
            "started_perf": time.perf_counter(),
        }
        self.current_output = []
        self.prompt_mode = None
        self.prompt_frame.grid_remove()
        self.input_text.delete("1.0", "end")
        self.input_text.configure(state="disabled")
        self.task_status.configure(text="执行中…", fg="#b7791f")
        self.run_button.configure(state="disabled")
        self.paste_button.configure(state="disabled")
        self.clear_input_button.configure(state="disabled")
        try:
            self._append_output(f"\nPS> {code}\n")
            session.execute(task_id, code, generation)
            self.after(250, self._watch_task, task_id, None, generation)
        except Exception as exc:
            self._delivery_failed(f"任务发送失败：{exc}")

    def _finish_task(self, exit_code, forced=False, diagnostic="", stopped=False):
        task = self.current_task
        if not task:
            return
        # Consume the task once, before any Tk call can re-enter the handler.
        self.current_task = None
        task.pop("generation", None)
        self._task_owner = None
        self._pending_delivery = {}
        self.prompt_mode = None
        elapsed = time.perf_counter() - task["started_perf"]
        if forced:
            status = "stopped" if stopped else "capture_failed"
            label = "已停止" if stopped else "采集失败"
        else:
            status = "success" if exit_code == 0 else "failed"
            label = "成功" if exit_code == 0 else f"失败（退出码 {exit_code}）"
        output = "".join(self.current_output)
        if forced:
            output += f"\n[输出未完整交付] {diagnostic}\n"
        task.update({
            "end": datetime.now().astimezone().isoformat(timespec="seconds"),
            "elapsed_seconds": round(elapsed, 3),
            "exit_code": exit_code,
            "status": status,
            "output": output,
        })
        self.last_output_complete = not forced
        code = "未知" if exit_code is None else exit_code
        self.last_result = output + f"\n\n[执行状态：{status}；退出码：{code}；耗时：{elapsed:.2f}s]"
        self.input_text.configure(state="normal")
        self.run_button.configure(state="normal")
        self.paste_button.configure(state="normal")
        self.clear_input_button.configure(state="normal")
        self.prompt_frame.grid_remove()
        self.task_status.configure(text=f"{label} · {elapsed:.2f}s", fg="#159b79" if status == "success" else "#b54747")
        self._save_report(task)
        if forced:
            self._append_output(f"\n[输出未完整交付] {diagnostic}\n")
        self._append_output(f"\n[执行{label}，耗时 {elapsed:.2f}s]\n")

    def _save_report(self, task):
        if not self.cfg.get("save_history_reports", True):
            return
        try:
            report_dir = Path(self.cfg["reports_dir"])
            report_dir.mkdir(parents=True, exist_ok=True)
            # Interactive replies are never added to the report.
            safe = dict(task)
            safe["command"] = self._redact(safe.get("command", ""))
            safe["output"] = self._redact(safe.get("output", ""))
            safe.pop("started_perf", None)
            path = report_dir / f"{datetime.now():%Y%m%d_%H%M%S}_{task['id']}.json"
            path.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            self._append_output(f"[报告保存失败] {exc}\n")

    @staticmethod
    def _redact(text):
        """Best-effort redaction for common credential formats before report storage."""
        result = str(text or "")
        result = re.sub(
            r"(-----BEGIN [A-Z ]*PRIVATE KEY-----).*?(-----END [A-Z ]*PRIVATE KEY-----)",
            r"\1<已隐藏>\2", result, flags=re.DOTALL
        )
        result = re.sub(
            r"(?i)(\bAuthorization\s*:\s*)(Bearer|Basic|Token)\s+[^\s,;]+",
            lambda match: match.group(1) + match.group(2) + " <已隐藏>", result
        )
        result = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer <已隐藏>", result)

        def redact_assignment(match):
            key, separator, double_value, single_value, plain_value = match.groups()
            if double_value is not None:
                value = '"<已隐藏>"'
            elif single_value is not None:
                value = "'<已隐藏>'"
            else:
                value = "<已隐藏>"
            return key + separator + value

        result = re.sub(
            r"""(?i)["']?\b(password|passwd|pwd|token|access[_-]?token|refresh[_-]?token|api[_-]?key|apikey|secret|client[_-]?secret)\b["']?(\s*[:=]\s*)(?:"([^"]*)"|'([^']*)'|([^\s,;&}]+))""",
            redact_assignment, result
        )
        result = re.sub(
            r"""(?i)(--(?:password|passwd|pwd|token|api[-_]?key|secret|authorization)(?:=|\s+))(?:"[^"]*"|'[^']*'|[^\s]+)""",
            r"\1<已隐藏>", result
        )
        return result

    def _show_prompt(self, prompt, secure=False, mode="readhost"):
        self.prompt_mode = mode
        self.prompt_secure = secure
        self.prompt_var.set(prompt or "请输入内容：")
        self.prompt_entry.configure(show="●" if secure else "")
        self.prompt_entry.delete(0, "end")
        self.prompt_frame.grid()
        self.prompt_entry.focus_set()
        self.task_status.configure(text="等待输入…", fg="#b7791f")

    def _send_prompt(self, _event=None):
        if not self.current_task or not self.prompt_mode:
            return "break"
        value = self.prompt_entry.get()
        session = self._task_owner
        try:
            session.send_input(value, self.prompt_mode, self.current_task["generation"])
            # Do not add interactive input to output or history.
            self.prompt_entry.delete(0, "end")
            self.prompt_frame.grid_remove()
            self.prompt_mode = None
            self.task_status.configure(text="执行中…", fg="#b7791f")
        except Exception as exc:
            self._append_output(f"[输入失败] {exc}\n")
        return "break"

    def stop_session(self):
        task = self.current_task
        session = self._task_owner if task else self._current_session()
        if not task:
            if not messagebox.askyesno("重启会话", "当前没有运行中的命令。确定重启当前终端会话吗？会清空变量和目录状态。"):
                return
        else:
            if not messagebox.askyesno("停止命令", "将中断当前命令并重启会话。此前定义的变量、函数和当前目录状态会丢失。继续吗？"):
                return
        # Confirmation runs a nested Tk loop. The task may already have ended.
        if session and task is self.current_task:
            try:
                session.stop_and_restart(task["id"] if task else None, task.get("generation") if task else None)
            except Exception as exc:
                self._append_output(f"[停止失败] {exc}\n")

    # Keep the transcript in RAM only, independent of Tk clipping and history.
    _transcript_limit = 16 * 1024 * 1024

    def _init_screen(self):
        self._transcript = io.StringIO()
        self._screen = ""
        self._rendered = self._column = 0
        self._render_timer = None
        self.output_text.bind("<Map>", self._schedule_render, add="+")

    def _append_output(self, text):
        if self._transcript is not None:
            if self._transcript.tell() + len(text) <= self._transcript_limit:
                self._transcript.write(text)
            else:
                # Never offer a truncated transcript as a successful full copy.
                self._transcript.close()
                self._transcript = None
        self._screen += text
        if len(self._screen) > 250000:
            self._screen = "[较早的屏幕输出已裁剪]\n" + self._screen[-200000:]
            self._rendered = self._column = 0
        self._schedule_render()

    def _schedule_render(self, _event=None):
        if self._render_timer is None and self.output_text.winfo_viewable():
            self._render_timer = self.after(20, self._render_screen)

    def _render_screen(self):
        self._render_timer = None
        widget = self.output_text
        if not widget.winfo_viewable() or self._rendered == len(self._screen):
            return
        # Tk's wrapped layout of a single huge logical line can block for
        # seconds. Only the view gets tagged breaks, never task or copy data.
        text = self._screen[self._rendered:]
        pieces = []
        pos = segment = 0
        for newline in re.finditer(r"\n|\Z", text):
            end = newline.start()
            while self._column + end - pos > 1024:
                cut = pos + 1024 - self._column
                pieces.extend((text[segment:cut], (), "\n", ("display-break",)))
                segment = pos = cut
                self._column = 0
            self._column = 0 if end < len(text) else self._column + end - pos
            pos = newline.end()
        if segment < len(text):
            pieces.extend((text[segment:], ()))
        widget.configure(state="normal")
        try:
            if not self._rendered:
                widget.delete("1.0", "end")
            if pieces:
                widget.insert("end", *pieces)
            self._rendered = len(self._screen)
            widget.see("end")
        finally:
            widget.configure(state="disabled")

    def _selection_text(self, widget, start, end):
        if widget is not vars(self).get("output_text"):
            return widget.get(start, end)
        parts = []
        while gap := widget.tag_nextrange("display-break", start, end):
            parts.append(widget.get(start, gap[0]))
            start = gap[1]
        parts.append(widget.get(start, end))
        return "".join(parts)

    def _cancel_auto_copy(self):
        job = vars(self).get("_auto_copy_job")
        if job is not None:
            self._auto_copy_job = None
            self.after_cancel(job)

    def _copy_text(self, label, text, silent=False):
        try:
            set_system_clipboard_text(text)
        except Exception as exc:
            self.task_status.configure(text=f"复制失败 · {exc}", fg="#b54747")
            if not silent:
                messagebox.showerror("复制失败", str(exc))
            return False
        if not silent:
            self.task_status.configure(text=_copy_feedback(label, text), fg="#159b79")
        return True

    def copy_current_result(self):
        self._cancel_auto_copy()
        if self.current_task:
            messagebox.showinfo("正在执行", "请等待任务结束后再复制本次结果。")
            return
        if not self.last_result:
            messagebox.showinfo("暂无结果", "当前没有可复制的本次任务结果。")
            return
        if not self.last_output_complete:
            messagebox.showwarning("输出不完整", "任务已停止或输出采集失败，无法复制完整的本次结果。")
            return
        self._copy_text("本次结果", self.last_result)

    def _copy_selection(self, widget, silent=False):
        self._cancel_auto_copy()
        selection = widget.tag_ranges("sel")
        if not selection:
            return False
        text = self._selection_text(widget, selection[0], selection[1])
        return bool(text) and self._copy_text("选中内容", text, silent)

    def _output_selection_released(self, _event=None):
        self._cancel_auto_copy()

        def copy_if_selected():
            self._auto_copy_job = None
            self._copy_selection(self.output_text, silent=True)

        self._auto_copy_job = self.after_idle(copy_if_selected)

    def _copy_output_shortcut(self, _event=None):
        self._copy_selection(self.output_text)
        return "break"

    def _copy_input_shortcut(self, _event=None):
        self._copy_selection(self.input_text)
        return "break"

    def _select_all_output(self, _event=None):
        self.output_text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _select_all_input(self, _event=None):
        self.input_text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def copy_output_line(self):
        if not self._copy_selection(self.output_text):
            messagebox.showinfo("没有选中内容", "请先在输出区域拖动鼠标选中需要复制的文本或单行。")

    def copy_result(self):
        self._cancel_auto_copy()
        if self._transcript is None:
            messagebox.showerror("无法复制全部输出", f"完整输出超过 {self._transcript_limit:,} 个字符。为避免遗漏，本次未复制。清空输出后可重新采集。")
            return
        text = self._transcript.getvalue()
        if not text:
            messagebox.showinfo("暂无输出", "清空后尚无终端输出。")
            return
        self._copy_text("全部输出", text)

    def clear_output(self):
        if self.current_task:
            messagebox.showinfo("正在执行", "命令执行期间不能清空输出。")
            return
        self._cancel_auto_copy()
        self._transcript = io.StringIO()
        self.last_output_complete = None
        self._screen = ""
        self._rendered = self._column = 0
        self.output_text.configure(state="normal")
        self.output_text.delete("1.0", "end")
        self.output_text.configure(state="disabled")
        self.current_output = []
        self.last_result = ""
        self.task_status.configure(text="就绪", fg="#718096")

    def _input_return(self, event):
        if event.state & 0x0001:  # Shift+Enter
            return None
        self.run_command()
        return "break"

    def _input_newline(self, _event):
        self.input_text.insert("insert", "\n")
        return "break"

    def _input_run(self, _event):
        self.run_command()
        return "break"

    def clear_input(self):
        if self.current_task:
            return
        self.input_text.delete("1.0", "end")
        self.input_text.focus_set()

    def _insert_clipboard_text(self):
        """Insert clipboard text at the current caret in the input editor."""
        try:
            clipboard_text = self.clipboard_get()
            self.input_text.insert("insert", clipboard_text)
            self.input_text.see("insert")
            return True
        except Exception:
            return False

    def _restore_input_focus(self):
        """Restore keyboard focus after Tk finishes the button-click event."""
        try:
            if self.winfo_exists() and not self.current_task:
                self.input_text.focus_force()
        except tk.TclError:
            pass

    def _paste_from_button(self):
        """Paste-button handler; defer focus restoration until the click finishes."""
        if self.current_task:
            return
        self._insert_clipboard_text()
        try:
            self.after_idle(self._restore_input_focus)
        except tk.TclError:
            pass

    def _paste_shortcut(self, _event=None):
        if self.current_task:
            return "break"
        self._insert_clipboard_text()
        return "break"

    def _right_click_paste(self, event):
        if self.current_task:
            return "break"
        try:
            self.input_text.mark_set("insert", f"@{event.x},{event.y}")
        except tk.TclError:
            pass
        self._insert_clipboard_text()
        try:
            self.after_idle(self._restore_input_focus)
        except tk.TclError:
            pass
        return "break"

    def _toggle_history_saving(self):
        enabled = bool(self.save_reports_var.get())
        previous = bool(self.cfg.get("save_history_reports", True))
        self.cfg["save_history_reports"] = enabled
        try:
            save_config(self.cfg)
            state = "已开启" if enabled else "已关闭"
            messagebox.showinfo("历史记录设置", f"执行历史保存{state}。已有记录不会被删除。")
        except Exception as exc:
            self.cfg["save_history_reports"] = previous
            self.save_reports_var.set(previous)
            messagebox.showerror("设置保存失败", f"无法保存历史记录设置：{exc}")

    def refresh_history(self):
        for item in self.history_tree.get_children():
            self.history_tree.delete(item)
        self.history_map.clear()
        folder = Path(self.cfg.get("reports_dir", ""))
        if not folder.exists():
            return
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files[:500]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                time_text = data.get("start", "")[:19].replace("T", " ")
                command = data.get("command", "").replace("\n", " ")
                command = command[:100] + ("…" if len(command) > 100 else "")
                status = {"success": "成功", "failed": "失败", "stopped": "已停止"}.get(data.get("status"), "未知")
                iid = self.history_tree.insert("", "end", values=(time_text, data.get("session_label", "普通权限"), command, status))
                self.history_map[iid] = path
            except Exception:
                continue

    def copy_selected_report(self):
        self._cancel_auto_copy()
        selected = self.history_tree.selection()
        if not selected:
            messagebox.showinfo("请选择记录", "请先选择一条历史记录。")
            return
        path = self.history_map.get(selected[0])
        if not path:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            text = f"命令：\n{data.get('command','')}\n\n执行结果：\n{data.get('output','')}\n\n状态：{data.get('status')}，退出码：{data.get('exit_code')}"
        except Exception as exc:
            messagebox.showerror("读取失败", str(exc))
            return
        if self._copy_text("记录", text):
            messagebox.showinfo("已复制", _copy_feedback("记录", text))

    def on_close(self):
        errors = []
        for resource in (self.normal_session, self.admin_session, self.admin_listener):
            if resource:
                try:
                    resource.close()
                except Exception as exc:
                    errors.append(str(exc))
        if errors:
            messagebox.showwarning("会话清理未完成", "\n".join(errors))
        self.destroy()


def main():
    if sys.version_info < (3, 10):
        messagebox.showerror("Python 版本不受支持", f"当前 Python 版本为 {sys.version.split()[0]}。请安装 Python 3.10 或更高版本后重试。")
        return
    if len(sys.argv) > 1 and sys.argv[1] == "--elevated-helper":
        args = {}
        tail = sys.argv[2:]
        for i, arg in enumerate(tail):
            if arg.startswith("--") and i + 1 < len(tail):
                args[arg[2:]] = tail[i + 1]
        elevated_helper(args.get("host", "127.0.0.1"), int(args.get("port", "0")), args.get("token", ""))
        return
    app = LocalAIStudio()
    app.mainloop()


if __name__ == "__main__":
    main()
