import jwt

key = "some-super-puper-secret"
payload = {
    "sub": "1234567890",
    "name": "Иван Иванов",
    "email": "ivan.ivanov@example.com",
    "realm_access": {
        "roles": ["admin"]
    },
    "exp": 1825027200,
    "nbf": 1793923200,
    "iat": 1793923200,
    "iss": "https://example.com",
    "aud": "https://example.com"
}
token = jwt.encode(payload, key, algorithm="HS256")
try:
    payload = jwt.decode(
        token,
        key,
        algorithms="HS256",
        audience="https://example.com",
        options={"require": ["realm_access"]}
    )
except jwt.ExpiredSignatureError:
    raise AttributeError("Token protuh")
except jwt.InvalidTokenError:
    raise AttributeError("Token invalid")

print(payload.get("realm_access").get("roles")[0])
