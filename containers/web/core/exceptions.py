class ConflictError(Exception):
    """The object changed after the version the user was working on."""

    def __init__(self, message, current):
        super().__init__(message)
        self.message = message
        self.current = current
