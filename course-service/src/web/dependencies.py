"""Request dependencies, overridable through app.dependency_overrides."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.core.identity import (
    AuthenticationError,
    CurrentUser,
    IdentityProvider,
    IdentityUnavailableError,
    Role,
)
from src.core.ports import CourseListCache, UnitOfWork

bearer = HTTPBearer(auto_error=False)


def get_identity_provider(request: Request) -> IdentityProvider:
    return request.app.state.identity_provider


async def get_current_user(
    provider: Annotated[IdentityProvider, Depends(get_identity_provider)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> CurrentUser:
    try:
        return await provider.authenticate(credentials.credentials if credentials else None)
    except AuthenticationError as exc:
        raise HTTPException(401, detail=exc.code, headers={
                            "WWW-Authenticate": "Bearer"}) from exc
    except IdentityUnavailableError as exc:
        raise HTTPException(503, detail="UPSTREAM_UNAVAILABLE") from exc


def require_roles(*roles: Role) -> Callable[..., Awaitable[CurrentUser]]:
    async def check(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
        if not user.roles.intersection(roles):
            raise HTTPException(403, detail="FORBIDDEN_ROLE")
        return user

    return check


def get_uow(request: Request) -> UnitOfWork:
    return request.app.state.uow_factory()


def get_course_list_cache(request: Request) -> CourseListCache | None:
    return getattr(request.app.state, "course_list_cache", None)


async def enforce_rate_limit(
    request: Request, user: Annotated[CurrentUser, Depends(get_current_user)]
) -> None:
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        return
    retry_after = await limiter.retry_after(user.user_id)
    if retry_after:
        raise HTTPException(
            429, detail="RATE_LIMIT_EXCEEDED", headers={"Retry-After": str(retry_after)}
        )


def service_dependency(service_type):
    def provide(request: Request, user: Annotated[CurrentUser, Depends(get_current_user)]):
        return service_type(
            request.app.state.uow_factory,
            user,
            timeout=request.app.state.settings.transaction_timeout_seconds,
        )

    return provide
