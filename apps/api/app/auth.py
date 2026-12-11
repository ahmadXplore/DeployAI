import os
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import Header, HTTPException
from jwt import PyJWKClient
from jwt.exceptions import PyJWTError, PyJWKClientConnectionError, PyJWKClientError

from . import storage


def auth_mode() -> str:
    configured = os.environ.get("DEPLOYAI_AUTH_MODE", "").strip().lower()
    return configured or ("neon" if storage.DATABASE_URL else "local")


def _auth_base_url() -> str:
    return os.environ.get("NEON_AUTH_BASE_URL", "").strip().rstrip("/")


def _jwks_url() -> str:
    configured = os.environ.get("NEON_AUTH_JWKS_URL", "").strip()
    return configured or f"{_auth_base_url()}/.well-known/jwks.json"


def _auth_origin() -> str:
    parsed = urlsplit(_auth_base_url())
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("NEON_AUTH_BASE_URL must be an HTTPS Neon Auth URL.")
    return f"{parsed.scheme}://{parsed.netloc}"


def validate_auth_configuration() -> None:
    mode = auth_mode()
    if mode not in {"local", "neon"}:
        raise RuntimeError("DEPLOYAI_AUTH_MODE must be 'local' or 'neon'.")
    if mode == "local":
        return
    if not storage.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required when managed Neon authentication is enabled.")
    _auth_origin()
    jwks = urlsplit(_jwks_url())
    if jwks.scheme != "https" or not jwks.netloc:
        raise RuntimeError("NEON_AUTH_JWKS_URL must be an HTTPS URL.")


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> PyJWKClient:
    return PyJWKClient(url, cache_keys=True)


def current_owner_id(authorization: str | None = Header(default=None)) -> str:
    mode = auth_mode()
    if mode == "local":
        return storage.LOCAL_OWNER_ID
    if mode != "neon":
        raise HTTPException(status_code=503, detail="Authentication is misconfigured.")
    try:
        validate_auth_configuration()
        origin = _auth_origin()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Neon authentication is misconfigured.") from exc

    scheme, separator, token = (authorization or "").partition(" ")
    if not separator or scheme.casefold() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        signing_key = _jwks_client(_jwks_url()).get_signing_key_from_jwt(token.strip())
        claims = jwt.decode(
            token.strip(),
            signing_key.key,
            algorithms=["EdDSA"],
            issuer=origin,
            audience=origin,
            leeway=60,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except PyJWKClientConnectionError as exc:
        raise HTTPException(
            status_code=503,
            detail="Could not verify the sign-in token with Neon Auth.",
        ) from exc
    except (PyJWTError, PyJWKClientError, ValueError) as exc:
        raise HTTPException(
            status_code=401,
            detail="The sign-in token is invalid or expired.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    owner_id = claims.get("sub")
    if not isinstance(owner_id, str) or not owner_id.strip():
        raise HTTPException(status_code=401, detail="The sign-in token has no user identity.")
    if claims.get("banned") is True:
        raise HTTPException(status_code=403, detail="This account is not permitted to use DeployAI.")
    return owner_id
