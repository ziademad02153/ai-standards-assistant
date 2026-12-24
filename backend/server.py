"""RAGURA on a server, without a window: the Task Scheduler starts run-server.bat, and that starts this program.

It runs the site as a program of its own and starts it again when it ends by itself or no longer answers. What the site says
goes to data/logs/ragura-<year>-<month>.log, every line with date and time. stop-server.bat ends it, for example for an update.
"""
from __future__ import annotations

import contextlib
import ctypes
import msvcrt
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "data" / "logs"
STOP = LOGS / "stop"  # stop-server.bat puts this file there
SILENT = 12  # checks in a row without a reply, about five minutes, after which the site is started again
WINDOWS = ctypes.WinDLL("kernel32")
WINDOWS.CreateJobObjectW.restype = WINDOWS.OpenProcess.restype = ctypes.c_void_p


def say(text: str) -> None:
    """A line in the log of the month. A log that cannot be written must not stop the site."""
    try:
        with open(LOGS / time.strftime("ragura-%Y-%m.log"), "a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text.rstrip()}\n")
    except OSError:
        pass


def hold():
    """The file that stays locked while this program runs; None when another one holds it."""
    LOGS.mkdir(parents=True, exist_ok=True)
    held = open(LOGS / "running", "a+")
    try:
        held.seek(0)
        msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
        return held
    except OSError:
        held.close()
        return None


def asked() -> int:
    """When stop-server.bat wrote the stop file, 0 without one."""
    try:
        return STOP.stat().st_mtime_ns
    except OSError:
        return 0


def normal_priority() -> None:
    """The Task Scheduler gives its programs a low priority, and Ollama takes a high one: on the same computer people would wait
    long for every page while an answer is written. The site inherits what is set here."""
    me = ctypes.c_void_p(-1)  # this program
    WINDOWS.SetPriorityClass(me, 0x20)  # processor
    ctypes.WinDLL("ntdll").NtSetInformationProcess(me, 33, ctypes.byref(ctypes.c_ulong(2)), 4)  # disk
    WINDOWS.SetProcessInformation(me, 0, ctypes.byref(ctypes.c_ulong(5)), 4)  # memory


def start(port: str) -> tuple:
    """The site as a program of its own, in one group with all the programs it starts. Windows ends the group together with
    this program, however that ends."""
    site = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", port, "--no-access-log"],
        cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    group = ctypes.c_void_p(WINDOWS.CreateJobObjectW(None, None))
    limits = ctypes.create_string_buffer(144)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION of 64-bit Windows
    struct.pack_into("<I", limits, 16, 0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    WINDOWS.SetInformationJobObject(group, 9, limits, len(limits))
    WINDOWS.AssignProcessToJobObject(group, ctypes.c_void_p(int(site._handle)))
    reader = threading.Thread(target=lambda: [say(line) for line in site.stdout], daemon=True)
    reader.start()
    return site, group, reader


def answers(port: str) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), 5) as line:
            line.sendall(b"GET /logo.svg HTTP/1.0\r\n\r\n")
            return bool(line.recv(1))
    except (OSError, ValueError):  # a wrong port is no number; the site itself says so in the log
        return False


def watch(site: subprocess.Popen, port: str, ended) -> str:
    """Waits until the site has ended, is to end, or has been silent for too long. Says what happened."""
    look, missed = 0.0, -20  # the first start on a new computer can take minutes
    while site.poll() is None and not ended():
        time.sleep(.5)
        if time.monotonic() >= look:
            missed = 0 if answers(port) else missed + 1
            if missed >= SILENT:
                return "runs but does not answer"
            look = time.monotonic() + 20
    return f"ended by itself (code {site.poll()})"


def run(port: str) -> int:
    for _ in range(40):  # the one before may still be ending
        held = hold()
        if held:
            break
        time.sleep(.5)
    else:
        print("RAGURA is already kept running here by another run-server.bat.")
        return 1
    old = asked()  # a stop file that is still there counts for nothing, only a new one does
    normal_priority()
    print(f"RAGURA runs on port {port}. What it says is written to {LOGS}. End it with stop-server.bat.", flush=True)
    starter = ctypes.c_void_p(WINDOWS.OpenProcess(0x100000, False, os.getppid()))  # "End" in the Task Scheduler ends only it

    def ended() -> str:
        if asked() not in (0, old):
            return "by stop-server.bat"
        return "with the task or window that started it" if starter and WINDOWS.WaitForSingleObject(starter, 0) == 0 else ""

    pause = 5
    try:
        while not ended():
            say(f"RAGURA starts on port {port}")
            since = time.monotonic()
            try:
                site, group, reader = start(port)
            except OSError as exc:  # Windows had no memory for it, for example
                what = f"could not be started: {exc}"
            else:
                try:
                    what = watch(site, port, ended)
                finally:  # also the programs it left behind
                    site.kill()
                    WINDOWS.TerminateJobObject(group, 1)
                    WINDOWS.CloseHandle(group)
                site.wait()
                reader.join(5)
            if not ended():
                pause = 10 if time.monotonic() - since > 600 else min(pause * 2, 300)
                say(f"RAGURA {what}. It starts again in {pause} seconds.")
                again = time.monotonic() + pause
                while time.monotonic() < again and not ended():
                    time.sleep(.5)
        say(f"RAGURA was ended {ended()}.")
    except KeyboardInterrupt:
        say("RAGURA was ended by hand.")
    with contextlib.suppress(OSError):
        STOP.unlink()
    return 0


def stop() -> int:
    if hold():
        print("RAGURA is not running here, or it was started with run.bat: then close its window.")
        return 0
    STOP.touch()
    for _ in range(80):
        time.sleep(.5)
        if hold():
            print("RAGURA has ended.")
            return 0
    print("RAGURA did not end. Restart the computer, or ask the person who set it up.")
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # the folder may have a name an old code page cannot print
    what = sys.argv[1] if len(sys.argv) > 1 else "8900"
    sys.exit(stop() if what == "stop" else run(what))
