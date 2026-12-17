import json
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends
from pydantic import ValidationError

from src.core.config import AuthSettings, Settings
from src.core.identity import AuthenticationError, CurrentUser, IdentityUnavailableError, Role
from src.infrastructure.identity import KeycloakIdentityProvider, MockIdentityProvider
from src.web.dependencies import get_current_user, require_roles


@pytest.fixture
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def auth_settings(**kwargs):
    return AuthSettings(
        provider="keycloak",
        keycloak_issuer="https://id.test/realms/courses",
        keycloak_audience="course-service",
        _env_file=None,
        **kwargs,
    )


def token(key, **overrides):
    claims = dict(
        sub=str(uuid4()),
        iss="https://id.test/realms/courses",
        aud="course-service",
        exp=datetime.now(UTC) + timedelta(minutes=5),
        realm_access={"roles": ["student", "unknown"]},
    )
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


def transport(key, calls):
    def respond(request):
        calls.append(str(request.url))
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": "https://id.test/realms/courses",
                    "jwks_uri": "https://id.test/keys",
                },
            )
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        return httpx.Response(200, json={"keys": [{**jwk, "kid": "test"}]})

    return httpx.MockTransport(respond)


async def test_valid_jwt_and_cached_keys(signing_key):
    calls = []
    async with httpx.AsyncClient(transport=transport(signing_key, calls)) as client:
        provider = KeycloakIdentityProvider(auth_settings(), client)
        encoded = token(signing_key)
        first = await provider.authenticate(encoded)
        assert await provider.authenticate(encoded) == first
        assert first.roles == frozenset({Role.STUDENT})
        assert len(calls) == 2
        unknown = jwt.encode({}, signing_key, algorithm="RS256", headers={"kid": "missing"})
        with pytest.raises(AuthenticationError):
            await provider.authenticate(unknown)
        assert len(calls) == 2


@pytest.mark.parametrize(
    "claims,code",
    [
        ({"exp": 1}, "TOKEN_EXPIRED"),
        ({"aud": "other"}, "TOKEN_INVALID"),
        ({"iss": "https://other.test"}, "TOKEN_INVALID"),
        ({"sub": "bad"}, "TOKEN_INVALID"),
        ({"nbf": 9999999999}, "TOKEN_INVALID"),
        ({"realm_access": None}, "TOKEN_INVALID"),
        ({"realm_access": {"roles": "admin"}}, "TOKEN_INVALID"),
    ],
)
async def test_invalid_claims(signing_key, claims, code):
    async with httpx.AsyncClient(transport=transport(signing_key, [])) as client:
        provider = KeycloakIdentityProvider(auth_settings(), client)
        with pytest.raises(AuthenticationError) as error:
            await provider.authenticate(token(signing_key, **claims))
        assert error.value.code == code


async def test_missing_malformed_wrong_algorithm_and_signature(signing_key):
    async with httpx.AsyncClient(transport=transport(signing_key, [])) as client:
        provider = KeycloakIdentityProvider(auth_settings(), client)
        for encoded in [
            None,
            "broken",
            jwt.encode({}, "x" * 32, algorithm="HS256"),
            token(rsa.generate_private_key(public_exponent=65537, key_size=2048)),
        ]:
            with pytest.raises(AuthenticationError):
                await provider.authenticate(encoded)


@pytest.mark.parametrize("mode", ["timeout", "status", "json", "origin"])
async def test_key_service_failures(signing_key, mode):
    def respond(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if mode == "status":
            return httpx.Response(503)
        if mode == "json":
            return httpx.Response(200, text="broken")
        return httpx.Response(
            200,
            json={
                "issuer": "https://id.test/realms/courses",
                "jwks_uri": "https://foreign.test/keys",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(IdentityUnavailableError):
            await KeycloakIdentityProvider(auth_settings(), client).authenticate(token(signing_key))


async def test_mock_is_fixed():
    user = CurrentUser(uuid4(), frozenset({Role.STUDENT}))
    provider = MockIdentityProvider(user)
    assert await provider.authenticate(None) == await provider.authenticate("ignored") == user


def test_configuration(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTH_PROVIDER", "mock")
    monkeypatch.setenv("AUTH_MOCK_ROLES", "admin,professor")
    monkeypatch.setenv("DEBUG", "release")
    settings = Settings(_env_file=None)
    assert settings.auth.provider == "mock"
    assert settings.app.debug is False
    for kwargs in [
        {"provider": "invalid"},
        {"provider": "keycloak"},
        {"provider": "mock", "mock_roles": "invalid"},
    ]:
        with pytest.raises(ValidationError):
            AuthSettings(_env_file=None, **kwargs)
    (tmp_path / ".env").write_text("AUTH_PROVIDER=mock\nAUTH_MOCK_USER_ID=" + str(UUID(int=5)))
    assert Settings().auth.mock_user_id == UUID(int=5)


def test_dependency_override_and_roles(app, app_client):
    @app.get("/test-user")
    async def current(user: Annotated[CurrentUser, Depends(require_roles(Role.ADMIN))]):
        return {"id": str(user.user_id)}

    user = CurrentUser(uuid4(), frozenset({Role.ADMIN}))
    app.dependency_overrides[get_current_user] = lambda: user
    assert app_client.get("/test-user").json() == {"id": str(user.user_id)}
    app.dependency_overrides.clear()
    assert app_client.get("/test-user").status_code == 403


def test_http_auth_failure_and_public_health(app, app_client):
    class MissingIdentity:
        async def authenticate(self, token):
            raise AuthenticationError("TOKEN_MISSING")

    app.state.identity_provider = MissingIdentity()
    response = app_client.get("/api/v1/courses")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert app_client.get("/api/v1/health").status_code == 200


def test_http_unavailable(app, app_client):
    class UnavailableIdentity:
        async def authenticate(self, token):
            raise IdentityUnavailableError()

    app.state.identity_provider = UnavailableIdentity()
    assert app_client.get("/api/v1/courses").status_code == 503


async def test_key_rotation_and_expiry(signing_key):
    replacement = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    active = {"key": signing_key, "kid": "test"}
    calls = []

    def respond(request):
        calls.append(str(request.url))
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": "https://id.test/realms/courses",
                    "jwks_uri": "https://id.test/keys",
                },
            )
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(active["key"].public_key()))
        return httpx.Response(200, json={"keys": [{**jwk, "kid": active["kid"]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = KeycloakIdentityProvider(auth_settings(), client)
        await provider.authenticate(token(signing_key))
        active.update(key=replacement, kid="rotated")
        provider._last_refresh -= 5
        encoded = jwt.encode(
            dict(
                sub=str(uuid4()),
                iss="https://id.test/realms/courses",
                aud="course-service",
                exp=9999999999,
            ),
            replacement,
            algorithm="RS256",
            headers={"kid": "rotated"},
        )
        await provider.authenticate(encoded)
        assert len(calls) == 4
        provider._expires = 0
        await provider.authenticate(encoded)
        assert len(calls) == 6


@pytest.mark.parametrize("metadata", [[], {"issuer": 5}, {"issuer": "wrong"}])
async def test_bad_discovery_metadata(signing_key, metadata):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=metadata))
    ) as client:
        with pytest.raises(IdentityUnavailableError):
            await KeycloakIdentityProvider(auth_settings(), client).authenticate(token(signing_key))


def test_keycloak_lifespan_closes_client():
    from fastapi.testclient import TestClient

    from src.web.app import create_app
    from src.web.lifespans import lifespan_app
    from src.web.routers import ROUTERS

    settings = Settings(auth=auth_settings(), _env_file=None)
    application = create_app(settings, ROUTERS, lifespan=lifespan_app)
    with TestClient(application) as client:
        provider = application.state.identity_provider
        assert isinstance(provider, KeycloakIdentityProvider)
        assert not provider.client.is_closed
        assert client.get("/api/v1/courses").status_code == 401
        assert client.get("/api/v1/health").status_code == 200
    assert provider.client.is_closed
