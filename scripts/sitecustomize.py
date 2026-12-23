"""Two things that every Python program of DeepSteam needs on an ordinary Windows computer.

**File paths of 260 characters and more.** Windows refuses such a path unless the program
says that it can deal with it (python.exe does) and a switch in the registry of the computer
is on. On an ordinary computer that switch is off, and only an administrator can turn it on.
The folder for the files of one answer already takes about 220 characters, so a web search,
an exam paper or an audio overview that kept a file there ended with "No such file or
directory". In the folder that the setup chooses on a computer without a second drive, no
quiz and no report could even begin. On GitHub's computers the switch is on, so no check
showed it.

Windows works the two conditions out once, when a program starts, and keeps the outcome as
one bit in the memory of the process. From then on it looks at that bit alone. The runtime
of Go sets it in every program it builds (``initLongPathSupport`` in
``runtime/os_windows.go``), and this file does the same for Python.

**Names in any script.** What a program prints for another one is written in the code page
of the computer, and a character that is missing there ended the program with
UnicodeEncodeError. On an English or a Japanese Windows, with the program in a folder that is
named in Chinese, the installation and every start ended that way, because the step that
checks the folder prints its name. A missing character is now printed as ``\\u5b66``, which is
also how JSON writes it.

Python loads this file by itself in each process of the packaged runtime: ``python313._pth``
names this folder and imports ``site``. It must stay small and must never keep a program
from starting.
"""

import sys

# Windows 10, version 1703: the first one that is known to keep the bit in this place.
_FIRST_BUILD = 15063
_BIT_FIELD = 3
_LONG_PATH_AWARE = 0x80


def _flags():
    """The byte of this process that holds the bit."""
    import ctypes

    process_block = ctypes.WinDLL("ntdll").RtlGetCurrentPeb
    process_block.argtypes = ()
    process_block.restype = ctypes.c_void_p
    return ctypes.c_ubyte.from_address(process_block() + _BIT_FIELD)


def allow_long_paths(allowed: bool = True) -> bool:
    """Set or clear the bit. Tells whether this system has it at all."""
    if sys.platform != "win32" or sys.getwindowsversion().build < _FIRST_BUILD:
        return False
    flags = _flags()
    if allowed:
        flags.value |= _LONG_PATH_AWARE
    else:
        flags.value &= ~_LONG_PATH_AWARE & 0xFF
    return True


def print_every_character() -> None:
    if sys.stdout is not None and sys.stdout.errors == "strict":
        sys.stdout.reconfigure(errors="backslashreplace")


for _prepare in (allow_long_paths, print_every_character):
    try:
        _prepare()
    except Exception:  # noqa: BLE001 - without it only what is described above fails, as before
        pass
