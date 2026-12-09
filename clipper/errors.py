"""Shared exception types.

Every failure the pipeline knows how to explain is a :class:`ClipperError`, so the
CLI can print a clean message instead of a traceback.
"""


class ClipperError(RuntimeError):
    """Base class for expected pipeline errors."""
