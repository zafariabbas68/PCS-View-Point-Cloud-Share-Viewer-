class PcsError(Exception):
    """An error that is safe to show to the user."""

    def __init__(self, message: str, code: str = "bad_request", status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


class NotFound(PcsError):
    def __init__(self, message: str = "Not found"):
        super().__init__(message, "not_found", 404)
