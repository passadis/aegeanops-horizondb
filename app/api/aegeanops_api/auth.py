"""Entra ID user authentication for the API (non-negotiable 3: the approver is an authenticated human).

Validates a v2 access token issued for this API's app registration:
  signature (tenant JWKS), issuer (this tenant), audience (the API's client ID), expiry, a delegated scope
  (`scp` contains the API scope) and a user object ID. App-only tokens (no `scp`, `idtyp=app`) are refused: a
  service identity, agents included, can never be the human behind an approval.
Settings come from the environment: AEGEANOPS_TENANT_ID, AEGEANOPS_API_CLIENT_ID, AEGEANOPS_API_SCOPE.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Settings:
    tenant_id: str
    client_id: str
    scope: str = "Faults.ReadWrite"

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @property
    def jwks_url(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/discovery/v2.0/keys"


@lru_cache
def settings() -> Settings:
    return Settings(os.environ["AEGEANOPS_TENANT_ID"], os.environ["AEGEANOPS_API_CLIENT_ID"],
                    os.environ.get("AEGEANOPS_API_SCOPE", "Faults.ReadWrite"))


@lru_cache
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


@dataclass(frozen=True)
class User:
    oid: uuid.UUID
    name: str


def validate(token: str, s: Settings, key=None) -> User:
    """Return the user, or raise jwt.InvalidTokenError / PermissionError. `key` is for tests only."""
    signing_key = key if key is not None else _jwks(s.jwks_url).get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, signing_key, algorithms=["RS256"], audience=[s.client_id, f"api://{s.client_id}"],
                        issuer=s.issuer, options={"require": ["exp", "iat", "iss", "aud", "oid", "tid"]})
    if claims.get("tid") != s.tenant_id:
        raise PermissionError("token from another tenant")
    if claims.get("idtyp") == "app" or "scp" not in claims:
        raise PermissionError("an app-only token cannot act for a human")
    if s.scope not in str(claims["scp"]).split():
        raise PermissionError(f"token lacks scope {s.scope}")
    return User(uuid.UUID(claims["oid"]), str(claims.get("preferred_username") or claims.get("name") or ""))


def current_user(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> User:
    if cred is None or cred.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in with Entra ID", {"WWW-Authenticate": "Bearer"})
    try:
        return validate(cred.credentials, settings())
    except PermissionError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(e)) from None
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"invalid token: {type(e).__name__}",
                            {"WWW-Authenticate": "Bearer"}) from None
