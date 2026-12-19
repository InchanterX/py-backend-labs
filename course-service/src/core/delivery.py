from enum import StrEnum


class DeliveryFailure(StrEnum):
    TIMEOUT = "TIMEOUT"
    NETWORK_ERROR = "NETWORK_ERROR"
    HTTP_ERROR = "HTTP_ERROR"
    UNSUPPORTED_EVENT = "UNSUPPORTED_EVENT"
    SEND_FAILED = "SEND_FAILED"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    ATTEMPTS_EXHAUSTED = "ATTEMPTS_EXHAUSTED"


class DeliveryError(Exception):
    def __init__(
        self,
        failure: DeliveryFailure,
        status: int | None = None,
        *,
        retryable: bool = True,
        retry_after: float | None = None,
    ):
        self.failure = failure
        self.code = f"{failure.value}_{status}" if status is not None else failure.value
        self.retryable = retryable
        self.retry_after = retry_after
        super().__init__(self.code)
