"""Validate a bearer token against the configured identity provider."""

import os
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import HTTPException
from jwt import PyJWKClient


@lru_cache(maxsize=4)
def _jwks(url: str) -> PyJWKClient:
    if urlsplit(url).scheme != "https":
        raise HTTPException(503, "OIDC JWKS must use HTTPS")
    return PyJWKClient(url, timeout=5)


def subject_from_token(token: str) -> str:
    issuer, audience, url = (os.getenv(key) for key in ("OIDC_ISSUER", "OIDC_AUDIENCE", "OIDC_JWKS_URL"))
    if not all((issuer, audience, url)):
        raise HTTPException(503, "OIDC provider is not configured")
    try:
        key = _jwks(url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except jwt.exceptions.PyJWKClientConnectionError:
        raise HTTPException(503, "OIDC signing keys unavailable") from None
    except jwt.PyJWTError:
        raise HTTPException(
            401, "Invalid or expired access token", headers={"WWW-Authenticate": "Bearer"}
        ) from None
    subject = claims["sub"]
    if not subject or len(subject) > 255 or "\x00" in subject:
        raise HTTPException(401, "Invalid OIDC subject")
    return subject
