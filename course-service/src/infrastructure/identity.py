"""Mock identity and asynchronous Keycloak discovery/JWKS adapter."""

import asyncio
import time
from typing import Any
from uuid import UUID

import httpx
import jwt

from src.core.config import AuthSettings
from src.core.identity import AuthenticationError, CurrentUser, IdentityUnavailableError, Role


class MockIdentityProvider:
    def __init__(self, user: CurrentUser):
        self.user = user

    async def authenticate(self, token: str | None) -> CurrentUser:
        # Mock adapter intentionally ignores credentials.
        del token
        return self.user


class KeycloakIdentityProvider:
    def __init__(self, settings: AuthSettings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client
        self._keys: dict[str, Any] = {}
        self._expires = 0.0
        self._lock = asyncio.Lock()
        self._last_refresh = float("-inf")

    async def _refresh(self) -> None:
        issuer = str(self.settings.keycloak_issuer).rstrip("/")
        try:
            discovery = await self.client.get(issuer + "/.well-known/openid-configuration")
            discovery.raise_for_status()
            metadata = discovery.json()
            if metadata["issuer"].rstrip("/") != issuer:
                raise ValueError("Unexpected issuer")
            url = httpx.URL(metadata["jwks_uri"])
            origin = httpx.URL(issuer)
            if (url.scheme, url.host, url.port) != (origin.scheme, origin.host, origin.port):
                raise ValueError("JWKS must belong to issuer origin")
            response = await self.client.get(url)
            response.raise_for_status()
            keys = {}
            for item in response.json()["keys"]:
                if (
                    item.get("kty") == "RSA"
                    and item.get("use", "sig") == "sig"
                    and item.get("alg", "RS256") == "RS256"
                ):
                    keys[item["kid"]] = jwt.PyJWK.from_dict(item, algorithm="RS256").key
            if not keys:
                raise ValueError("No signing keys")
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            jwt.PyJWTError,
        ) as exc:
            raise IdentityUnavailableError() from exc
        self._keys = keys
        self._last_refresh = time.monotonic()
        self._expires = self._last_refresh + self.settings.jwks_cache_seconds

    async def _key(self, kid: str) -> Any:
        async with self._lock:
            now = time.monotonic()
            # Bound refreshes triggered by arbitrary unknown kids.
            if now >= self._expires or (kid not in self._keys and now - self._last_refresh >= 5):
                await self._refresh()
            if kid not in self._keys:
                raise AuthenticationError()
            return self._keys[kid]

    async def authenticate(self, token: str | None) -> CurrentUser:
        if not token:
            raise AuthenticationError("TOKEN_MISSING")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
                raise AuthenticationError()
            key = await self._key(header["kid"])
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=str(self.settings.keycloak_issuer).rstrip("/"),
                audience=self.settings.keycloak_audience,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
            user_id = UUID(claims["sub"])
            raw_roles = claims.get("realm_access", {}).get("roles", [])
            if not isinstance(raw_roles, list) or not all(isinstance(r, str) for r in raw_roles):
                raise AuthenticationError()
            roles = frozenset(Role(r) for r in raw_roles if r in Role)
            return CurrentUser(user_id, roles)
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("TOKEN_EXPIRED") from exc
        except (jwt.PyJWTError, ValueError, TypeError, AttributeError) as exc:
            raise AuthenticationError() from exc
