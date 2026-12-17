class DomainError(Exception):
    def __init__(self, status: int, code: str, message: str | None = None):
        self.status = status
        self.code = code
        self.message = message or code.replace("_", " ").capitalize()
        super().__init__(self.message)
