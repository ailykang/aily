#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windowless auto-restarting supervisor for float_chat External Agent API (+ optional Cloudflare Tunnel).

Designed for Windows logon auto-start via Task Scheduler (`setup_ext_bridge.ps1`):
  - Starts automatically when you sign in to Windows, stops cleanly when the PC shuts down.
  - Runs without opening any console window (pythonw.exe + CREATE_NO_WINDOW).
  - Enforces single-instance execution via a Windows Named Mutex.
  - Automatically restarts `ext_api.py` or `cloudflared` after 5 seconds if either exits unexpectedly.
"""
import argparse
import atexit
import ctypes
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
EXT_API_SCRIPT = BASE_DIR / "ext_api.py"
LOG_FILE = BASE_DIR / "ext_bridge.log"
MAX_LOG_BYTES = 512 * 1024
DEFAULT_PORT = 8771
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_PROCS = {}
_STOP = False
_MUTEX_HANDLE = None


def _log(msg):
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_LOG_BYTES:
            old = LOG_FILE.with_suffix(".log.old")
            if old.exists():
                old.unlink()
            LOG_FILE.rename(old)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def _acquire_single_instance(mutex_name="Local\\AILY_ExtChat_Bridge_v1"):
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    if not handle:
        return True
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def _port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def _python_exe():
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(exe)


def find_cloudflared(explicit_path=None):
    """Locate cloudflared binary from explicit arg, env var, project root, or PATH."""
    candidates = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_bin = os.environ.get("AILY_CLOUDFLARED_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin))
    candidates.extend([
        ROOT_DIR / "cloudflared.exe",
        BASE_DIR / "cloudflared.exe",
        Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
        Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
    ])
    for cand in candidates:
        if cand.exists():
            return str(cand)
    found = shutil.which("cloudflared")
    return found or None


def resolve_tunnel_config(explicit_path=None):
    """Resolve optional Cloudflare Named Tunnel YAML config path."""
    candidates = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_cfg = os.environ.get("AILY_TUNNEL_CONFIG", "").strip()
    if env_cfg:
        candidates.append(Path(env_cfg))
    cf_dir = Path.home() / ".cloudflared"
    candidates.extend([
        cf_dir / "config-aily-chat.yml",
        cf_dir / "config.yml",
    ])
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def build_bridge_commands(host="127.0.0.1", port=DEFAULT_PORT, cloudflared_bin=None, tunnel_config=None, python_exe=None):
    """Build subprocess commands for ext_api.py and (if configured) cloudflared Named Tunnel."""
    py = python_exe or _python_exe()
    ext_cmd = [py, "-X", "utf8", str(EXT_API_SCRIPT), "--host", str(host), "--port", str(port)]
    cf_cmd = None
    if cloudflared_bin and tunnel_config:
        cf_cmd = [
            str(cloudflared_bin),
            "tunnel",
            "--config",
            str(tunnel_config),
            "--no-autoupdate",
            "run",
        ]
    return ext_cmd, cf_cmd


def _spawn(name, cmd, cwd):
    log_fh = LOG_FILE.open("ab")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
    finally:
        log_fh.close()
    _log(f"started {name} (pid={proc.pid})")
    return proc


def _terminate_all():
    global _STOP
    _STOP = True
    for name, proc in list(_PROCS.items()):
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            _log(f"stopped {name} (pid={proc.pid})")
    _PROCS.clear()


def _on_signal(_signum, _frame):
    _terminate_all()
    sys.exit(0)


def main():
    ap = argparse.ArgumentParser(description="AILY External Agent API + Cloudflare Tunnel auto-restarting bridge")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--cloudflared", default=None, help="Path to cloudflared executable (optional)")
    ap.add_argument("--tunnel-config", default=None, help="Path to Cloudflare Named Tunnel YAML config (optional)")
    args = ap.parse_args()

    if not _acquire_single_instance():
        return

    atexit.register(_terminate_all)
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except Exception:
                pass

    if not EXT_API_SCRIPT.exists():
        _log(f"missing {EXT_API_SCRIPT}; exiting")
        return

    cf_bin = find_cloudflared(args.cloudflared)
    cf_cfg = resolve_tunnel_config(args.tunnel_config)
    ext_cmd, cf_cmd = build_bridge_commands(
        host=args.host,
        port=args.port,
        cloudflared_bin=cf_bin,
        tunnel_config=cf_cfg,
    )

    _log(f"AILY External Chat Bridge supervisor started (port={args.port}, tunnel={'on' if cf_cmd else 'off'})")
    next_retry = {"ext_api": 0.0, "cloudflared": 0.0}

    while not _STOP:
        now = time.monotonic()

        ext_p = _PROCS.get("ext_api")
        if ext_p is None or ext_p.poll() is not None:
            if ext_p is not None:
                _log(f"ext_api exited (code={ext_p.returncode}); restarting in 5s")
                _PROCS["ext_api"] = None
                next_retry["ext_api"] = now + 5.0
            elif now >= next_retry["ext_api"]:
                if not _port_open(args.host, args.port):
                    _PROCS["ext_api"] = _spawn("ext_api", ext_cmd, BASE_DIR)
                else:
                    next_retry["ext_api"] = now + 5.0

        if cf_cmd:
            cf_p = _PROCS.get("cloudflared")
            if cf_p is None or cf_p.poll() is not None:
                if cf_p is not None:
                    _log(f"cloudflared exited (code={cf_p.returncode}); restarting in 5s")
                    _PROCS["cloudflared"] = None
                    next_retry["cloudflared"] = now + 5.0
                elif now >= next_retry["cloudflared"]:
                    _PROCS["cloudflared"] = _spawn("cloudflared", cf_cmd, ROOT_DIR)

        time.sleep(3.0)


if __name__ == "__main__":
    main()
