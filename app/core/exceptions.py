class CognifyException(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class ServiceUnavailableError(CognifyException):
    pass


class ResourceNotFoundError(CognifyException):
    pass
