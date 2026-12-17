from enum import StrEnum


class DeliveryFailure(StrEnum):
    TIMEOUT = "TIMEOUT"
    NETWORK_ERROR = "NETWORK_ERROR"
    HTTP_ERROR = "HTTP_ERROR"
    UNSUPPORTED_EVENT = "UNSUPPORTED_EVENT"
    SEND_FAILED = "SEND_FAILED"


class DeliveryError(Exception):
    def __init__(self, failure: DeliveryFailure, status: int | None = None):
        self.code = f"{failure.value}_{status}" if status is not None else failure.value
        super().__init__(self.code)
