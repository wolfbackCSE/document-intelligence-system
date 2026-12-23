class PermanentError(Exception):
    """Retrying cannot help (corrupted, encrypted, unsupported or oversized file)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
