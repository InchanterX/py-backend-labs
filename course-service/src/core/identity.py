"""Identity port shared by authentication adapters and application code."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class Role(StrEnum):
    ADMIN = "admin"
    PROFESSOR = "professor"
    STUDENT = "student"


@dataclass(frozen=True)
class CurrentUser:
    user_id: UUID
    roles: frozenset[Role]


class IdentityProvider(Protocol):
    async def authenticate(self, token: str | None) -> CurrentUser: ...


class AuthenticationError(Exception):
    def __init__(self, code: str = "TOKEN_INVALID"):
        super().__init__(code)
        self.code = code


class IdentityUnavailableError(Exception):
    """The provider cannot currently obtain trusted signing keys."""
