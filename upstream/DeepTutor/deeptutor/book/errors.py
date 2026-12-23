"""Lightweight public exceptions for the Book runtime."""


class BookPausedError(RuntimeError):
    """Raised when a paused book rejects compilation work."""


class OutlineUnavailable(RuntimeError):
    """The model wrote no outline a book could be made from."""


class BookModelGone(RuntimeError):
    """The settings no longer hold the model that a book is written with."""

    def __init__(self) -> None:
        super().__init__(
            "The model this book is written with was removed or replaced in the settings. "
            "Choose its model again at the top of the book, then go on."
        )


__all__ = ["BookModelGone", "BookPausedError", "OutlineUnavailable"]
