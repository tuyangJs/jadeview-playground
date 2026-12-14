"""Bounded, opt-in Windows handoff for reopening the same Playground window."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from hashlib import sha256
import json
import os

_GRACE_MS = 5000
_ACK_MS = 900
_EVENT_MODIFY_STATE = 0x0002
_SYNCHRONIZE = 0x00100000
_ERROR_ALREADY_EXISTS = 183
_WAIT_OBJECT_0 = 0


def reopen_key(data, library, frontend, dev):
    """Keep distinct data, runtime versions and frontends completely separate."""
    def identify(path):
        path = path.resolve()
        return os.path.normcase(str(path)), path.stat().st_mtime_ns if path.is_file() else None

    key = json.dumps([os.path.normcase(str(data.resolve())), identify(library),
                      identify(frontend if frontend.is_file() else frontend / "index.html"),
                      dev], ensure_ascii=False)
    return sha256(key.encode("utf-8")).hexdigest()


class QuickReopen:
    def __init__(self, key):
        base = "Local\\JadeView.Playground.Reopen." + key
        self.request_name, self.ack_name = base + ".Request", base + ".Ack"
        self.request = self.ack = None
        self.kernel = kernel = C.WinDLL("kernel32", use_last_error=True)
        for name, args, result in (
            ("CreateEventW", [C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR], W.HANDLE),
            ("OpenEventW", [W.DWORD, W.BOOL, W.LPCWSTR], W.HANDLE),
            ("CloseHandle", [W.HANDLE], W.BOOL),
            ("SetEvent", [W.HANDLE], W.BOOL),
            ("WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD),
        ):
            fn = getattr(kernel, name)
            fn.argtypes, fn.restype = args, result

    @property
    def parked(self):
        return self.request is not None

    def activate_existing(self):
        request = self.kernel.OpenEventW(_EVENT_MODIFY_STATE, False, self.request_name)
        if not request:
            return False
        ack = self.kernel.OpenEventW(_SYNCHRONIZE, False, self.ack_name)
        try:
            return bool(ack and self.kernel.SetEvent(request) and
                        self.kernel.WaitForSingleObject(ack, _ACK_MS) == _WAIT_OBJECT_0)
        finally:
            if ack:
                self.kernel.CloseHandle(ack)
            self.kernel.CloseHandle(request)

    def park(self):
        if self.parked:
            return False
        for field, name in (("ack", self.ack_name), ("request", self.request_name)):
            C.set_last_error(0)
            handle = self.kernel.CreateEventW(None, False, False, name)
            if not handle or C.get_last_error() == _ERROR_ALREADY_EXISTS:
                if handle:
                    self.kernel.CloseHandle(handle)
                self.close()
                return False
            setattr(self, field, handle)
        return True

    def wait(self):
        return self.parked and self.kernel.WaitForSingleObject(self.request, _GRACE_MS) == _WAIT_OBJECT_0

    def confirm(self):
        if self.ack:
            self.kernel.SetEvent(self.ack)

    def close(self):
        for field in ("request", "ack"):
            handle = getattr(self, field)
            if handle:
                self.kernel.CloseHandle(handle)
                setattr(self, field, None)
