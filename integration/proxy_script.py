"""What the proxy script (PAC) in the Windows settings says about one address (ADR 0100).

v2rayN, Clash Verge and the networks of some schools and companies name no
proxy, but the address of a script that chooses one for every page. Windows
fetches the script and runs it (WinHTTP); nothing of it runs here.
"""
from __future__ import annotations

from functools import lru_cache
import logging
import time
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

SETTINGS = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
#: The program behind the script may have ended. A question waits so long for it, and not again while the answer is kept.
WAIT_MS = 1500
KEPT_S = 20


def script_address() -> str | None:
    """The script that Windows is set to use at this moment."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETTINGS) as key:
            address = str(winreg.QueryValueEx(key, 'AutoConfigURL')[0]).strip()
    except (ImportError, OSError):
        return None
    return address if urlsplit(address).scheme in ('http', 'https') else None


def proxy_by_script(script: str, url: str) -> str | None:
    """The first proxy that ``script`` names for ``url``, or None for the direct way."""
    parts, period = urlsplit(url), int(time.monotonic() // KEPT_S)
    return None if _silent.get(script) == period else _asked(script, f'{parts.scheme}://{parts.netloc}/', period)


#: The period in which a script could not be used: one wait is enough for all addresses.
_silent: dict[str, int] = {}


@lru_cache(maxsize=64)
def _asked(script: str, url: str, period: int) -> str | None:
    try:
        named = _windows_says(script, url)
    except OSError as exc:
        _silent[script] = period
        log.warning('The proxy script of this computer could not be used: Windows error %s', exc.winerror)
        return None
    # "PROXY a:1; PROXY b:2" comes back as "a:1;b:2", and one for https alone as "https=a:1".
    first = named.replace(';', ' ').split()[:1]
    return 'http://' + first[0].rpartition('=')[2] if first else None


def _windows_says(script: str, url: str) -> str:
    import ctypes
    from ctypes import wintypes

    class Options(ctypes.Structure):
        _fields_ = [('flags', wintypes.DWORD), ('detect', wintypes.DWORD), ('script', wintypes.LPCWSTR),
                    ('reserved', ctypes.c_void_p), ('reserved2', wintypes.DWORD), ('sign_in', wintypes.BOOL)]

    class Answer(ctypes.Structure):
        _fields_ = [('access', wintypes.DWORD), ('proxy', ctypes.c_void_p), ('bypass', ctypes.c_void_p)]

    http, kernel = ctypes.WinDLL('winhttp', use_last_error=True), ctypes.WinDLL('kernel32')
    http.WinHttpOpen.restype = ctypes.c_void_p
    http.WinHttpOpen.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    http.WinHttpSetTimeouts.argtypes = [ctypes.c_void_p, *[ctypes.c_int] * 4]
    http.WinHttpGetProxyForUrl.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(Options), ctypes.POINTER(Answer)]
    http.WinHttpCloseHandle.argtypes = [ctypes.c_void_p]
    kernel.GlobalFree.argtypes, kernel.GlobalFree.restype = [ctypes.c_void_p], ctypes.c_void_p

    session = http.WinHttpOpen('DeepSteam', 1, None, None, 0)  # WINHTTP_ACCESS_TYPE_NO_PROXY
    if not session:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        http.WinHttpSetTimeouts(session, *[WAIT_MS] * 4)
        answer = Answer()
        if not http.WinHttpGetProxyForUrl(session, url, ctypes.byref(Options(flags=2, script=script)), ctypes.byref(answer)):  # WINHTTP_AUTOPROXY_CONFIG_URL
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(answer.proxy) if answer.proxy else ''
        finally:
            for text in (answer.proxy, answer.bypass):
                if text:
                    kernel.GlobalFree(text)
    finally:
        http.WinHttpCloseHandle(session)
