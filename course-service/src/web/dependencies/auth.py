from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.core.schemas.auth import CurrentUser
from src.core.security import verify_token

bearer = HTTPBearer(auto_error=False)


def get_token(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> str:
    if auth is None or not auth.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Empty auth token given",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return auth.credentials


def get_current_user(
    token: Annotated[str, Depends(get_token)],
) -> CurrentUser:
    try:
        payload = verify_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Auth token signature has expired",
            headers={
                "WWW-Authenticate": (
                    'Bearer error="invalid_token", error_description="The access token expired"'
                )
            },
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from exc

    subject = payload.get("sub")
    realm_access = payload.get("realm_access")
    roles = realm_access.get("roles") if isinstance(realm_access, dict) else None
    if (
        not isinstance(subject, str)
        or not isinstance(roles, list)
        or not all(isinstance(role, str) for role in roles)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    return CurrentUser(subject=subject, roles=set(roles))


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def required_roles(allowed_roles: list[str] | None):
    def check_roles(user: CurrentUserDep) -> CurrentUser:
        if allowed_roles is None:
            return user

        allowed = False
        for role in user.roles:
            if role in allowed_roles:
                allowed = True
                break

        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Forbidden",
                headers={"WWW-Authenticate": 'Bearer error="insufficient_scope"'},
            )
        return user

    return check_roles
