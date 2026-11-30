"""Errors reported by the bridge command interface."""


class GameError(Exception):
    """A command or game operation was refused."""

    def __init__(self, message, *, stage=None, code=None, details=None):
        super().__init__(message)
        self.stage = stage
        self.code = code
        self.details = details
