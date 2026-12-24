"""Encrypt only this Harness profile with the current Windows user's DPAPI."""
from __future__ import annotations
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time

class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_byte))]

def crypt(data: bytes, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Harness credentials require Windows DPAPI")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob_pointer = ctypes.POINTER(Blob)
    crypt32.CryptProtectData.argtypes = [blob_pointer, ctypes.c_wchar_p, blob_pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob_pointer]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [blob_pointer, ctypes.POINTER(ctypes.c_wchar_p), blob_pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob_pointer]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    raw = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_byte)))
    result = Blob()
    if decrypt:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    else:
        ok = crypt32.CryptProtectData(ctypes.byref(source), "DeepSteam Harness", None, None, None, 1, ctypes.byref(result))
    if not ok:
        raise RuntimeError("Windows credential encryption failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)

def when_released(operation):
    """Wait while a virus scan or a search index holds the file (ADR 0025)."""
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6):
        try:
            return operation()
        except PermissionError:
            time.sleep(wait)
    return operation()

def main() -> None:
    # The Host writes UTF-8 and reads it. As text, Python would take the code page of the
    # computer, and a folder named in Chinese would be another folder or none at all.
    value = json.load(sys.stdin.buffer)
    path = Path(value["path"])
    if not path.is_absolute() or path.name != "credentials.dpapi":
        raise ValueError("Invalid Harness credential path")
    if value["action"] == "read":
        result = json.loads(crypt(base64.b64decode(when_released(path.read_bytes)), True)) if path.exists() else {}
        print(json.dumps(result))
    elif value["action"] == "write":
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = base64.b64encode(crypt(json.dumps(value["value"], ensure_ascii=False).encode("utf-8")))
        temporary = path.with_suffix(".new")
        temporary.write_bytes(encoded)
        when_released(lambda: os.replace(temporary, path))
        print("{}")
    else:
        raise ValueError("Unknown credential operation")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print('{"error":"credential_storage_failed"}')
        sys.exit(1)
