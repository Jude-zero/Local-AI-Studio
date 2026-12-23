# -*- coding: utf-8 -*-
"""Local AI Studio - lightweight ChatGPT-to-Windows execution bridge."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "Local AI Studio"
APP_VERSION = "1.0.11"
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

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    GMEM_MOVEABLE = 0x0002
    CF_UNICODETEXT = 13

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
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    normalized_text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    payload = (normalized_text + "\0").encode("utf-16le")
    memory = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
    if not memory:
        raise OSError("无法为剪贴板分配内存。")

    transferred = False
    opened = False
    try:
        pointer = kernel32.GlobalLock(memory)
        if not pointer:
            raise OSError("无法锁定剪贴板内存。")
        try:
            ctypes.memmove(pointer, payload, len(payload))
        finally:
            kernel32.GlobalUnlock(memory)

        for attempt in range(10):
            if user32.OpenClipboard(None):
                opened = True
                break
            if attempt < 9:
                time.sleep(0.05)
        if not opened:
            raise OSError("无法打开 Windows 剪贴板，可能正被其他程序占用。")

        if not user32.EmptyClipboard():
            raise OSError("无法清空 Windows 剪贴板。")
        if not user32.SetClipboardData(CF_UNICODETEXT, memory):
            raise OSError("Windows 拒绝写入剪贴板数据。")
        transferred = True
    finally:
        if opened:
            user32.CloseClipboard()
        if not transferred:
            kernel32.GlobalFree(memory)

    # Reopen and read back the OS-owned clipboard data before reporting success.
    if not user32.OpenClipboard(None):
        raise OSError("剪贴板已写入，但无法重新打开进行验证。")
    try:
        stored = user32.GetClipboardData(CF_UNICODETEXT)
        if not stored:
            raise OSError("剪贴板验证失败：未能读取文本数据。")
        pointer = kernel32.GlobalLock(stored)
        if not pointer:
            raise OSError("剪贴板验证失败：无法读取文本内存。")
        try:
            actual = ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(stored)
        if actual != normalized_text:
            raise OSError("剪贴板验证失败：写入内容与回读内容不一致。")
    finally:
        user32.CloseClipboard()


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
} catch {}

function global:Read-Host {
    [CmdletBinding()]
    param(
        [Parameter(Position=0)][string]$Prompt,
        [switch]$AsSecureString
    )
    $p = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$Prompt))
    $secureFlag = if ($AsSecureString) { '1' } else { '0' }
    [Console]::Out.WriteLine()
    [Console]::Out.WriteLine('__LOCALAI_PROMPT__|' + $p + '|' + $secureFlag)
    [Console]::Out.Flush()
    $reply = [Console]::In.ReadLine()
    if ($null -eq $reply) { return $null }
    if ($reply.StartsWith('INPUT|')) {
        $value = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($reply.Substring(6)))
    } else {
        $value = $reply
    }
    if ($AsSecureString) {
        return ConvertTo-SecureString -String $value -AsPlainText -Force
    }
    return $value
}

[Console]::Out.WriteLine('__LOCALAI_READY__')
[Console]::Out.Flush()
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ($line -eq 'QUIT') { break }
    if ($line.StartsWith('EXEC|')) {
        $parts = $line.Split('|', 3)
        if ($parts.Length -lt 3) { continue }
        $taskId = $parts[1]
        try {
            $code = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[2]))
            $global:LASTEXITCODE = 0
            # Snapshot existing errors so this task only reports new ErrorRecords.
            $__LOCALAI_ErrorBefore = @($global:Error)
            try {
                # Suppress PowerShell's redirected CLIXML error stream. The ErrorRecords
                # remain in $Error and are emitted below as plain UTF-8 protocol lines.
                Invoke-Expression -Command $code 2>$null
                $ok = $?
                $rc = 0
                if (-not $ok) { $rc = 1 }
                if ($global:LASTEXITCODE -is [int] -and $global:LASTEXITCODE -ne 0) { $rc = [int]$global:LASTEXITCODE }
            } catch {
                $rc = 1
            }
            $__LOCALAI_NewErrors = @()
            foreach ($__LOCALAI_Err in $global:Error) {
                $isOld = $false
                foreach ($__LOCALAI_OldErr in $__LOCALAI_ErrorBefore) {
                    if ([object]::ReferenceEquals($__LOCALAI_Err, $__LOCALAI_OldErr)) {
                        $isOld = $true
                        break
                    }
                }
                if ($isOld) { break }
                $__LOCALAI_NewErrors += $__LOCALAI_Err
            }
            if ($__LOCALAI_NewErrors.Count -gt 0) {
                [array]::Reverse($__LOCALAI_NewErrors)
                foreach ($__LOCALAI_Err in $__LOCALAI_NewErrors) {
                    $errorText = $__LOCALAI_Err.ToString()
                    if ($__LOCALAI_Err.InvocationInfo -and $__LOCALAI_Err.InvocationInfo.PositionMessage) {
                        $errorText += "`n" + $__LOCALAI_Err.InvocationInfo.PositionMessage.Trim()
                    }
                    $errorPayload = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($errorText))
                    [Console]::Out.WriteLine('__LOCALAI_ERROR__|' + $errorPayload)
                }
                if ($rc -eq 0) { $rc = 1 }
            }
        } catch {
            [Console]::Error.WriteLine($_.ToString())
            $rc = 1
        }
        [Console]::Out.WriteLine()
        [Console]::Out.WriteLine('__LOCALAI_DONE__|' + $taskId + '|' + $rc)
        [Console]::Out.Flush()
    }
}
'''


def encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


class PowerShellSession:
    """One long-lived PowerShell process with a small line-based control protocol."""
    def __init__(self, callback):
        self.callback = callback
        self.proc = None
        self.write_lock = threading.Lock()
        self.reader_thread = None
        self.current_id = None
        self.current_output = []
        self.alive = False
        self.protocol_nonce = secrets.token_hex(12)
        self.protocol = protocol_tokens(self.protocol_nonce)
        self.done_prefix = self.protocol["done"]
        self.error_prefix = self.protocol["error"]
        self.prompt_prefix = self.protocol["prompt"]
        self.ready_prefix = self.protocol["ready"]
        self.start()

    def emit(self, event: dict):
        try:
            self.callback(event)
        except Exception:
            pass

    def start(self):
        # Generate fresh protocol markers for every process start, including restarts.
        self.protocol_nonce = secrets.token_hex(12)
        self.protocol = protocol_tokens(self.protocol_nonce)
        self.done_prefix = self.protocol["done"]
        self.error_prefix = self.protocol["error"]
        self.prompt_prefix = self.protocol["prompt"]
        self.ready_prefix = self.protocol["ready"]
        exe = ps_executable()
        if not Path(exe).exists():
            self.emit({"type": "error", "text": "找不到 Windows PowerShell 5.1。"})
            return False
        try:
            self.proc = subprocess.Popen(
                [exe, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded_command(BOOTSTRAP_PS.replace(DONE_PREFIX, self.done_prefix).replace(ERROR_PREFIX, self.error_prefix).replace(PROMPT_PREFIX, self.prompt_prefix).replace(READY_PREFIX, self.ready_prefix))],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
            self.alive = True
            self.reader_thread = threading.Thread(target=self._read_loop, daemon=True)
            self.reader_thread.start()
            return True
        except Exception as exc:
            self.alive = False
            self.emit({"type": "error", "text": f"PowerShell 启动失败：{exc}"})
            return False

    def _write_line(self, line: str):
        with self.write_lock:
            if not self.proc or self.proc.poll() is not None or not self.proc.stdin:
                raise RuntimeError("PowerShell 会话未运行")
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()

    def execute(self, task_id: str, code: str):
        self.current_id = task_id
        self.current_output = []
        payload = base64.b64encode(code.encode("utf-8")).decode("ascii")
        self._write_line(f"EXEC|{task_id}|{payload}")

    def send_input(self, text: str, mode: str = "readhost"):
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        if mode == "native":
            self._write_line(text)
        else:
            self._write_line("INPUT|" + payload)

    @staticmethod
    def _terminate_process_tree(proc):
        """Stop this session process and its descendants without touching unrelated processes."""
        if not proc or proc.poll() is not None:
            return
        if os.name == "nt":
            try:
                result = subprocess.run(
                    ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=10, creationflags=CREATE_NO_WINDOW
                )
                if result.returncode == 0:
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
                    return
            except Exception:
                pass
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass

    def stop_and_restart(self):
        old = self.proc
        self.alive = False
        self._terminate_process_tree(old)
        self.emit({"type": "reset", "text": "当前命令已停止，会话已重启；此前变量和目录状态已清空。"})
        self.start()

    def close(self):
        try:
            if self.proc and self.proc.poll() is None:
                try:
                    self._write_line("QUIT")
                except Exception:
                    pass
                self._terminate_process_tree(self.proc)
        except Exception:
            pass
        self.alive = False

    def _read_loop(self):
        proc = self.proc
        buffer = ""
        native_prompt_shown = False
        clixml_pending = False
        clixml_lines = None

        def emit_clixml(xml_text):
            """Convert redirected Windows PowerShell error-stream CLIXML to readable text."""
            try:
                root = ET.fromstring(xml_text.lstrip("\ufeff"))
                messages = []
                for node in root.iter():
                    if node.attrib.get("N") == "Message" and node.text:
                        message = node.text.strip()
                        if message and message not in messages:
                            messages.append(message)
                if messages:
                    for message in messages:
                        self.current_output.append(message)
                        self.emit({"type": "output", "text": message})
                else:
                    fallback = "PowerShell 返回了错误信息，但未能提取可读文本。"
                    self.current_output.append(fallback)
                    self.emit({"type": "output", "text": fallback})
            except Exception:
                fallback = "PowerShell 返回了无法解析的 CLIXML 错误信息。"
                self.current_output.append(fallback)
                self.emit({"type": "output", "text": fallback})

        def handle_line(raw_line):
            nonlocal clixml_pending, clixml_lines
            line = raw_line.rstrip("\r\n")

            # PowerShell errors are emitted as an explicit UTF-8 protocol line,
            # avoiding the lossy/variable CLIXML stderr transport.
            if line.startswith(self.error_prefix):
                try:
                    message = base64.b64decode(line[len(self.error_prefix):], validate=True).decode("utf-8", "replace")
                except Exception:
                    message = "无法解码 PowerShell 错误信息。"
                display = "[错误] " + message
                self.current_output.append(display)
                self.emit({"type": "output", "text": display})
                return

            # Windows PowerShell 5.1 writes a '#< CLIXML' marker to redirected
            # stderr. Hide the marker itself; if an XML payload follows, decode
            # its ErrorRecord.Message fields into normal readable output.
            if clixml_lines is not None:
                clixml_lines.append(line)
                xml_text = "\n".join(clixml_lines)
                if "</Objs>" in xml_text:
                    emit_clixml(xml_text)
                    clixml_lines = None
                return
            if clixml_pending:
                stripped = line.lstrip("\ufeff \t")
                if not stripped:
                    return
                if stripped.startswith("<Objs") or stripped.startswith("<?xml"):
                    clixml_lines = [stripped]
                    if "</Objs>" in stripped:
                        emit_clixml(stripped)
                        clixml_lines = None
                    return
                clixml_pending = False
            if line.strip() == "#< CLIXML":
                clixml_pending = True
                return

            if line == self.ready_prefix:
                self.emit({"type": "ready"})
                return
            if line.startswith(self.prompt_prefix):
                parts = line.split("|", 2)
                prompt = ""
                secure = False
                try:
                    prompt = base64.b64decode(parts[1]).decode("utf-8", "replace") if len(parts) > 1 else ""
                    secure = len(parts) > 2 and parts[2] == "1"
                except Exception:
                    pass
                self.emit({"type": "prompt", "prompt": prompt, "secure": secure, "mode": "readhost"})
                return
            if line.startswith(self.done_prefix):
                parts = line.split("|", 2)
                task_id = parts[1] if len(parts) > 1 else ""
                try:
                    rc = int(parts[2]) if len(parts) > 2 else 1
                except ValueError:
                    rc = 1
                self.emit({"type": "done", "id": task_id, "exit_code": rc})
                self.current_id = None
                return
            if line:
                self.current_output.append(line)
                self.emit({"type": "output", "text": line})

        try:
            while proc and proc.stdout:
                char = proc.stdout.read(1)
                if char == "":
                    break
                buffer += char
                if not native_prompt_shown and not buffer.startswith(self.prompt_prefix):
                    if re.search(r"(?i)(\[Y\].*yes|\(Y/N\)|\[Y/N\]|are you sure|do you want to continue|continue\?\s*$|proceed\?\s*$)", buffer):
                        native_prompt_shown = True
                        self.emit({"type": "prompt", "prompt": buffer[-180:].strip(), "secure": False, "mode": "native"})
                if char == "\n":
                    handle_line(buffer)
                    buffer = ""
                    native_prompt_shown = False
                elif len(buffer) > 100000:
                    # Avoid unbounded memory if a process emits a very long line.
                    self.current_output.append(buffer)
                    self.emit({"type": "output", "text": buffer})
                    buffer = ""
                    native_prompt_shown = False
            if buffer:
                handle_line(buffer)
            if clixml_lines is not None:
                emit_clixml("\n".join(clixml_lines))
            if self.proc is proc and self.alive:
                self.alive = False
                self.emit({"type": "disconnected", "text": "PowerShell 会话已退出。"})
        except Exception as exc:
            if self.proc is proc and self.alive:
                self.alive = False
                self.emit({"type": "error", "text": f"读取 PowerShell 输出失败：{exc}"})



class AdminSessionClient:
    def __init__(self, sock: socket.socket, callback, reader=None):
        self.sock = sock
        self.callback = callback
        self.write_lock = threading.Lock()
        self.file = reader or sock.makefile("r", encoding="utf-8", errors="replace")
        self.alive = True
        threading.Thread(target=self._read_loop, daemon=True).start()

    def send(self, payload: dict):
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self.write_lock:
            self.sock.sendall(data)

    def execute(self, task_id, code):
        self.send({"type": "exec", "id": task_id, "code": code})

    def send_input(self, text, mode="readhost"):
        self.send({"type": "input", "text": text, "mode": mode})

    def stop_and_restart(self):
        self.send({"type": "stop"})

    def close(self):
        try:
            self.send({"type": "close"})
        except Exception:
            pass
        self.alive = False
        try:
            self.sock.close()
        except Exception:
            pass

    def _read_loop(self):
        try:
            for line in self.file:
                if not line:
                    break
                try:
                    obj = json.loads(line)
                    if obj.get("type") == "event":
                        self.callback(obj.get("event", {}))
                except Exception:
                    continue
        except Exception:
            pass
        self.alive = False
        self.callback({"type": "disconnected", "text": "管理员会话已断开。"})


def elevated_helper(host: str, port: int, token: str):
    """Elevated helper: owns an elevated PowerShell process and bridges it over loopback TCP."""
    sock = socket.create_connection((host, port), timeout=30)
    sock.settimeout(None)
    reader = sock.makefile("r", encoding="utf-8", errors="replace")
    write_lock = threading.Lock()

    def send(obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with write_lock:
            sock.sendall(data)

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
            try:
                msg = json.loads(line)
            except Exception:
                continue
            kind = msg.get("type")
            try:
                if kind == "exec":
                    session.execute(str(msg.get("id", "")), str(msg.get("code", "")))
                elif kind == "input":
                    session.send_input(str(msg.get("text", "")), str(msg.get("mode", "readhost")))
                elif kind == "stop":
                    session.stop_and_restart()
                elif kind == "close":
                    break
            except Exception as exc:
                send({"type": "event", "event": {"type": "error", "text": str(exc)}})
    finally:
        session.close()
        try:
            sock.close()
        except Exception:
            pass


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
        self.normal_session = PowerShellSession(lambda event: self._session_event("normal", event))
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
        # Keep all five output actions on one compact, equal-width row.
        action_row = tk.Frame(output_actions, bg="#ffffff")
        action_row.pack(fill="x")
        for column in range(5):
            action_row.grid_columnconfigure(column, weight=1, uniform="output_actions")
        ttk.Button(action_row, text="复制本次结果", command=self.copy_current_result).grid(
            row=0, column=0, sticky="ew", padx=(0, 3)
        )
        ttk.Button(action_row, text="复制全部输出", command=self.copy_result).grid(
            row=0, column=1, sticky="ew", padx=3
        )
        ttk.Button(action_row, text="复制选中内容", command=self.copy_output_line).grid(
            row=0, column=2, sticky="ew", padx=3
        )
        ttk.Button(action_row, text="清空输出", command=self.clear_output).grid(
            row=0, column=3, sticky="ew", padx=3
        )
        self.stop_button = ttk.Button(
            action_row, text="停止并重启会话", style="Danger.TButton", command=self.stop_session
        )
        self.stop_button.grid(row=0, column=4, sticky="ew", padx=(3, 0))
        status_row = tk.Frame(output_actions, bg="#ffffff")
        status_row.pack(fill="x", pady=(5, 0))
        self.task_status = tk.Label(status_row, text="就绪", bg="#ffffff", fg="#718096")
        self.task_status.pack(side="right")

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
            f, text="输入区：右键 / Ctrl+V / Shift+Insert 粘贴 · Enter 执行 · Shift+Enter 换行；输出区：拖选自动复制 / Ctrl+C 复制",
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
        self.after(0, lambda: self._apply_environment(results))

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
            self.after(0, lambda: self._admin_connected(client, reader))
        except Exception as exc:
            self.after(0, lambda e=str(exc): self._admin_failed(e))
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
        self.admin_session = AdminSessionClient(client, lambda event: self._session_event("admin", event), reader=reader)
        self.session_var.set("管理员权限")
        self.active_session = "admin"
        self.session_status.configure(text="管理员会话已连接", fg="#159b79")
        self._append_output("\n[管理员会话已连接]\n")

    def _admin_failed(self, error):
        self.admin_waiting = False
        self.session_status.configure(text="普通权限会话", fg="#159b79")
        messagebox.showwarning("管理员权限未开启", error)

    def _session_event(self, which, event):
        self.after(0, lambda: self._handle_session_event(which, event))

    def _handle_session_event(self, which, event):
        etype = event.get("type")
        if etype == "ready":
            if which == "normal":
                self.session_status.configure(text="普通权限会话已连接", fg="#159b79")
        elif etype == "output":
            text = event.get("text", "")
            self._append_output(text + "\n")
            if self.current_task and self.current_task.get("session") == which:
                self.current_output.append(text)
        elif etype == "prompt":
            self._show_prompt(event.get("prompt", "请输入内容："), bool(event.get("secure")), event.get("mode", "readhost"))
        elif etype == "done":
            if self.current_task and self.current_task.get("id") == event.get("id"):
                self._finish_task(int(event.get("exit_code", 1)))
        elif etype == "reset":
            self._append_output("\n[会话已重启] " + event.get("text", "") + "\n")
            if self.current_task:
                self._finish_task(130, forced=True)
        elif etype == "disconnected":
            self._append_output("\n[会话断开] " + event.get("text", "") + "\n")
            if self.current_task and self.current_task.get("session") == which:
                self._finish_task(1, forced=True)
            if which == "admin":
                self.admin_session = None
                self.active_session = "normal"
                self.session_var.set("普通权限")
                self.session_status.configure(text="管理员会话已断开", fg="#b7791f")
        elif etype == "error":
            self._append_output("\n[错误] " + event.get("text", "") + "\n")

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
        if not session or not getattr(session, "alive", True):
            messagebox.showwarning("终端未就绪", "当前 PowerShell 会话尚未连接，请稍后重试或重新启动软件。")
            return
        task_id = uuid.uuid4().hex[:12]
        self.current_task = {
            "id": task_id,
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
        self._append_output(f"\nPS> {code}\n")
        try:
            session.execute(task_id, code)
        except Exception as exc:
            self._append_output(f"[执行失败] {exc}\n")
            self._finish_task(1, forced=True)

    def _finish_task(self, exit_code: int, forced=False):
        if not self.current_task:
            return
        task = self.current_task
        elapsed = time.perf_counter() - task["started_perf"]
        task.update({
            "end": datetime.now().astimezone().isoformat(timespec="seconds"),
            "elapsed_seconds": round(elapsed, 3),
            "exit_code": exit_code,
            "status": "success" if exit_code == 0 else "stopped" if exit_code == 130 else "failed",
            "output": "\n".join(self.current_output),
        })
        self._save_report(task)
        self.last_result = task.get("output", "") + f"\n\n[执行状态：{task['status']}；退出码：{exit_code}；耗时：{elapsed:.2f}s]"
        self.current_task = None
        self.prompt_mode = None
        self.prompt_frame.grid_remove()
        self.input_text.configure(state="normal")
        self.run_button.configure(state="normal")
        self.paste_button.configure(state="normal")
        self.clear_input_button.configure(state="normal")
        label = "成功" if exit_code == 0 else "已停止" if exit_code == 130 else f"失败（退出码 {exit_code}）"
        self.task_status.configure(text=f"{label} · {elapsed:.2f}s", fg="#159b79" if exit_code == 0 else "#b54747")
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
        session = self.admin_session if self.current_task.get("session") == "admin" else self.normal_session
        try:
            session.send_input(value, self.prompt_mode)
            # Do not add interactive input to output or history.
            self.prompt_entry.delete(0, "end")
            self.prompt_frame.grid_remove()
            self.prompt_mode = None
            self.task_status.configure(text="执行中…", fg="#b7791f")
        except Exception as exc:
            self._append_output(f"[输入失败] {exc}\n")
        return "break"

    def stop_session(self):
        if not self.current_task:
            if not messagebox.askyesno("重启会话", "当前没有运行中的命令。确定重启当前终端会话吗？会清空变量和目录状态。"):
                return
        else:
            if not messagebox.askyesno("停止命令", "将中断当前命令并重启会话。此前定义的变量、函数和当前目录状态会丢失。继续吗？"):
                return
        session = self._current_session()
        if session:
            try:
                session.stop_and_restart()
            except Exception as exc:
                self._append_output(f"[停止失败] {exc}\n")

    def _append_output(self, text):
        self.output_text.configure(state="normal")
        self.output_text.insert("end", text)
        try:
            char_count = self.output_text.count("1.0", "end-1c", "chars")[0]
            if char_count > 250000:
                excess = char_count - 200000
                self.output_text.delete("1.0", f"1.0 + {excess} chars")
                self.output_text.insert("1.0", "[较早的屏幕输出已裁剪；历史记录（如已启用）保留完整任务记录。]\n")
        except (tk.TclError, TypeError, IndexError):
            pass
        self.output_text.see("end")
        self.output_text.configure(state="disabled")

    def copy_current_result(self):
        text = "\n".join(self.current_output) if self.current_task else self.last_result
        if not text:
            messagebox.showinfo("暂无结果", "当前没有可复制的本次任务结果。")
            return
        try:
            set_system_clipboard_text(text)
            self.task_status.configure(text="本次结果已复制并验证", fg="#159b79")
        except Exception as exc:
            self.task_status.configure(text="复制失败", fg="#b54747")
            messagebox.showerror("复制失败", f"无法可靠写入系统剪贴板：{exc}")

    def _copy_selection(self, widget, silent=False):
        try:
            selection = widget.tag_ranges("sel")
            if not selection:
                return False
            text = widget.get(selection[0], selection[1])
            if not text:
                return False
            set_system_clipboard_text(text)
            if not silent:
                self.task_status.configure(text="选中内容已复制并验证", fg="#159b79")
            return True
        except Exception as exc:
            if not silent:
                self.task_status.configure(text="复制失败", fg="#b54747")
                messagebox.showerror("复制失败", f"无法可靠写入系统剪贴板：{exc}")
            return False

    def _output_selection_released(self, _event=None):
        # Let Tk finish updating the selection before copying it.
        try:
            self.after_idle(lambda: self._copy_selection(self.output_text, silent=True))
        except tk.TclError:
            pass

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
        # Copy the complete text currently visible in the output panel.
        text = self.output_text.get("1.0", "end-1c")
        try:
            set_system_clipboard_text(text)
            self.task_status.configure(text="结果已复制并验证", fg="#159b79")
        except Exception as exc:
            self.task_status.configure(text="复制失败", fg="#b54747")
            messagebox.showerror("复制失败", f"无法可靠写入系统剪贴板：{exc}")

    def clear_output(self):
        if self.current_task:
            messagebox.showinfo("正在执行", "命令执行期间不能清空输出。")
            return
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
            set_system_clipboard_text(text)
            messagebox.showinfo("已复制", "报告内容已写入并验证系统剪贴板。")
        except Exception as exc:
            messagebox.showerror("读取失败", str(exc))

    def on_close(self):
        try:
            if self.normal_session:
                self.normal_session.close()
            if self.admin_session:
                self.admin_session.close()
            if self.admin_listener:
                self.admin_listener.close()
        except Exception:
            pass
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
