class ApiError(Exception):
    """Carries the common error envelope (A2 Section 7.5): error_code, message, retryable."""

    def __init__(self, status, error_code, message, retryable=False, **extra):
        self.status = status
        self.body = {"error_code": error_code, "message": message, "retryable": retryable, **extra}
