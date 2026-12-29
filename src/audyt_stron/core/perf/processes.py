"""Procesy zewnętrzne (Chromium, Node.js z Lighthouse) z gwarancją zamknięcia całego drzewa.

W Windows proces startuje wstrzymany, trafia do obiektu zadania (Job Object) z flagą
``KILL_ON_JOB_CLOSE`` i dopiero wtedy jest wznawiany – wszystkie procesy potomne (np. procesy
renderujące Chromium) należą do tego samego zadania. ``terminate()`` kończy całe zadanie,
a zamknięcie uchwytu (także przy awarii aplikacji) zabija pozostałe procesy. W innych
systemach proces dostaje własną grupę procesów, kończoną sygnałem.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
_CREATE_SUSPENDED = 0x00000004
_CREATE_NO_WINDOW = 0x08000000
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
_PROCESS_ALL_NEEDED = 0x0001 | 0x0100 | 0x0200 | 0x0800 | 0x1000  # terminate, quota, …
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


class _Win32:
    """Minimalne wiązania WinAPI (ctypes) – tworzone tylko w Windows."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")

        class IoCounters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in (
                    "ReadOperationCount",
                    "WriteOperationCount",
                    "OtherOperationCount",
                    "ReadTransferCount",
                    "WriteTransferCount",
                    "OtherTransferCount",
                )
            ]

        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimit),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        self.ExtendedLimit = ExtendedLimit
        k = self.kernel32
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        k.QueryInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
        )
        k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
        self.wintypes = wintypes

    def create_job(self) -> int:
        job = self.kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(self.ctypes.get_last_error(), "CreateJobObjectW")
        info = self.ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = self.kernel32.SetInformationJobObject(
            job,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            self.ctypes.byref(info),
            self.ctypes.sizeof(info),
        )
        if not ok:
            self.kernel32.CloseHandle(job)
            raise OSError(self.ctypes.get_last_error(), "SetInformationJobObject")
        return int(job)

    def open_process(self, pid: int) -> int:
        handle = self.kernel32.OpenProcess(_PROCESS_ALL_NEEDED, False, pid)
        if not handle:
            raise OSError(self.ctypes.get_last_error(), "OpenProcess")
        return int(handle)

    def assign(self, job: int, process: int) -> None:
        if not self.kernel32.AssignProcessToJobObject(job, process):
            raise OSError(self.ctypes.get_last_error(), "AssignProcessToJobObject")

    def resume(self, process: int) -> None:
        status = self.ntdll.NtResumeProcess(process)
        if status != 0:
            raise OSError(status, "NtResumeProcess")

    def terminate_job(self, job: int) -> None:
        self.kernel32.TerminateJobObject(job, 1)

    def close(self, handle: int) -> None:
        self.kernel32.CloseHandle(handle)

    def job_pids(self, job: int) -> list[int]:
        ctypes = self.ctypes
        capacity = 256

        class PidList(ctypes.Structure):
            _fields_ = [
                ("NumberOfAssignedProcesses", self.wintypes.DWORD),
                ("NumberOfProcessIdsInList", self.wintypes.DWORD),
                ("ProcessIdList", ctypes.c_size_t * capacity),
            ]

        info = PidList()
        ok = self.kernel32.QueryInformationJobObject(
            job, _JOB_OBJECT_BASIC_PROCESS_ID_LIST, ctypes.byref(info), ctypes.sizeof(info), None
        )
        if not ok:
            return []
        return [int(info.ProcessIdList[i]) for i in range(info.NumberOfProcessIdsInList)]

    def is_alive(self, pid: int) -> bool:
        handle = self.kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = self.wintypes.DWORD()
            if not self.kernel32.GetExitCodeProcess(handle, self.ctypes.byref(code)):
                return False
            return code.value == _STILL_ACTIVE
        finally:
            self.kernel32.CloseHandle(handle)


_win32: _Win32 | None = None


def _api() -> _Win32:
    global _win32
    if _win32 is None:
        _win32 = _Win32()
    return _win32


def pid_alive(pid: int) -> bool:
    """Czy proces o podanym PID nadal działa (do diagnostyki i testów)."""
    if IS_WINDOWS:
        return _api().is_alive(pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class ManagedProcess:
    """Proces potomny razem z całym drzewem procesów, które uruchomi."""

    def __init__(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
        stdout: IO[Any] | int | None = subprocess.DEVNULL,
        stderr: IO[Any] | int | None = subprocess.DEVNULL,
        name: str = "",
    ) -> None:
        self.name = name or Path(args[0]).name
        self._job: int | None = None
        self._pids: set[int] = set()
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": stdout,
            "stderr": stderr,
            "cwd": str(cwd) if cwd else None,
            "env": dict(env) if env is not None else None,
        }
        if IS_WINDOWS:
            api = _api()
            kwargs["creationflags"] = _CREATE_SUSPENDED | _CREATE_NO_WINDOW
            self.process = subprocess.Popen(list(args), **kwargs)
            handle = None
            try:
                self._job = api.create_job()
                handle = api.open_process(self.process.pid)
                api.assign(self._job, handle)
                api.resume(handle)
            except OSError:
                log.exception("Nie udało się umieścić procesu %s w obiekcie zadania", self.name)
                if handle is not None:
                    try:
                        api.resume(handle)
                    except OSError:
                        self.process.kill()
            finally:
                if handle is not None:
                    api.close(handle)
        else:
            kwargs["start_new_session"] = True
            self.process = subprocess.Popen(list(args), **kwargs)
        self._pids.add(self.process.pid)
        log.info("Uruchomiono proces %s (PID %d)", self.name, self.process.pid)

    @property
    def pid(self) -> int:
        return self.process.pid

    def poll(self) -> int | None:
        return self.process.poll()

    def wait(self, timeout: float | None = None) -> int:
        return self.process.wait(timeout)

    def tree_pids(self) -> list[int]:
        """PID procesu i jego potomków (w Windows – wszystkie procesy obiektu zadania)."""
        if IS_WINDOWS and self._job is not None:
            pids = _api().job_pids(self._job)
            self._pids.update(pids)
            return pids
        return [self.process.pid] if self.process.poll() is None else []

    def known_pids(self) -> set[int]:
        """Wszystkie PID widziane w trakcie działania (do sprawdzenia po zamknięciu)."""
        self.tree_pids()
        return set(self._pids)

    def terminate(self, timeout: float = 10.0) -> None:
        """Kończy proces i całe jego drzewo; bezpieczne przy wielokrotnym wywołaniu."""
        if IS_WINDOWS and self._job is not None:
            self.tree_pids()
            _api().terminate_job(self._job)
        elif not IS_WINDOWS and self.process.poll() is None:
            with contextlib.suppress(OSError):
                kill_group = getattr(os, "killpg", None)
                kill_signal = getattr(signal, "SIGKILL", None)
                if kill_group is not None and kill_signal is not None:
                    kill_group(self.process.pid, kill_signal)
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            log.warning("Proces %s (PID %d) nie zakończył się", self.name, self.process.pid)
        self.close()

    def close(self) -> None:
        """Zwalnia uchwyt zadania (w Windows zamyka wtedy także pozostałe procesy)."""
        if IS_WINDOWS and self._job is not None:
            _api().close(self._job)
            self._job = None

    def __enter__(self) -> ManagedProcess:
        return self

    def __exit__(self, *exc: object) -> None:
        self.terminate()

    def __del__(self) -> None:  # ostatnia linia obrony – uchwyt zadania nie może wyciec
        with contextlib.suppress(Exception):
            self.close()
