"""Lightweight public exceptions for the Book runtime."""


class BookPausedError(RuntimeError):
    """Raised when a paused book rejects compilation work."""


class OutlineUnavailable(RuntimeError):
    """The model wrote no outline a book could be made from."""


__all__ = ["BookPausedError", "OutlineUnavailable"]
