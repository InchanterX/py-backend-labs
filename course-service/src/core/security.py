from functools import lru_cache

import jwt


@lru_cache
def get_jwk_client():
    url = ""
    jwk_client = jwt.PyJWKClient(url, cache_jwk_set=True, lifespan=300, timeout=5)
    return jwk_client


def get_key(token: str):
    client = get_jwk_client()
    signing_key = client.get_signing_key_from_jwt(token)
    return signing_key


def verify_token(token: str) -> dict:
    signing_key = get_key(token)
    payload = jwt.decode(
        token,
        signing_key.key,
        algorithms=["HS256"],
        audience="https://example.com",
        issuer="https://example.com",
        options={
            "require": ["realm_access", "sub", "exp"],
        },
    )

    return payload
