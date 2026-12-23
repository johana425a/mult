"""Three things that every Python program of DeepSteam needs on an ordinary Windows computer.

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

**Files that a virus scanner has open.** A scanner, a search index or a backup opens a file
that was just written, for some hundredths of a second up to about a second. Windows refuses
to move, replace or delete it during that time. Files are stored in about a hundred places,
and the work ended there with "The process cannot access the file because it is being used by
another process". These calls now try again. For our Node programs
``patient_files.cjs`` does the same.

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
    if sys.stdout is not None:
        sys.stdout.reconfigure(errors="backslashreplace")


# How long to wait before each new try, 1.2 seconds in all.
_PAUSES = (0.05, 0.1, 0.2, 0.35, 0.5)
# A file that stays open longer belongs to a program that shows it. The others in its folder
# are not waited for soon after, or deleting a folder with many of them would take minutes.
_NOT_AGAIN_SECONDS = 10.0
# Windows: a folder with an open file, or an open file that would be replaced; an open file.
_IN_FOLDER, _IN_USE = 5, 32


def wait_for_other_programs() -> None:
    """Try again to move or delete what another program has open for a moment."""
    if sys.platform != "win32":
        return
    import os
    import time

    given_up = {}

    def patient(name, passing):
        at_once = getattr(os, name)

        def call(*where, **options):
            for pause in (*_PAUSES, None):
                try:
                    return at_once(*where, **options)
                except PermissionError as error:
                    if error.winerror not in passing:
                        raise
                    folder = os.path.dirname(error.filename or "")
                    if given_up.get(folder, 0) > time.monotonic():
                        raise
                    if pause is None:
                        given_up[folder] = time.monotonic() + _NOT_AGAIN_SECONDS
                        raise
                time.sleep(pause)

        call.__name__ = call.__qualname__ = name
        call.__module__ = "os"
        setattr(os, name, call)

    # A folder that is not empty and a file marked read-only are refused at once, as before.
    for name in ("unlink", "remove", "rmdir"):
        patient(name, (_IN_USE,))
    for name in ("replace", "rename"):
        patient(name, (_IN_FOLDER, _IN_USE))


for _prepare in (allow_long_paths, print_every_character, wait_for_other_programs):
    try:
        _prepare()
    except Exception:  # noqa: BLE001 - without it only what is described above fails, as before
        pass
