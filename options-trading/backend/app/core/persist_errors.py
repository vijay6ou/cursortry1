"""Raised when durable checkpoint writes fail — mutations must fail closed."""


class PersistError(RuntimeError):
    """Disk/checkpoint write failed; trading mutations must not claim success."""
