"""Validate access tokens and delegate each request to its Paperless identity."""

import json
from pathlib import Path
from typing import NamedTuple

import jwt

SEARCH = "bff:search:read"
READ = "bff:documents:read"
WRITE = "bff:documents:write"


class ApiError(Exception):
    def __init__(self, status, code, *, challenge=None):
        self.status = status
        self.code = code
        self.challenge = challenge


class Identity(NamedTuple):
    subject: str
    paperless_token: str


class Access:
    def __init__(self, config):
        self.issuer = config["issuer"]
        self.audience = config["audience"]
        self.keys = {}
        for key in config["jwks"]["keys"]:
            kid = key["kid"]
            if not kid or kid in self.keys or key.get("kty") != "RSA":
                raise ValueError("Expected unique RSA verification keys")
            if key.get("alg", "RS256") != "RS256" or key.get("use", "sig") != "sig":
                raise ValueError("Expected RS256 signing keys")
            self.keys[kid] = jwt.PyJWK.from_dict(key, algorithm="RS256").key
        self.tokens = config["paperless_tokens"]
        if not self.issuer or not self.audience or not self.keys or not self.tokens:
            raise ValueError(
                "Issuer, audience, verification keys and identity mapping required"
            )
        if any(
            not isinstance(token, str) or not token.strip()
            for token in self.tokens.values()
        ):
            raise ValueError("Each mapped identity needs a Paperless token")

    @classmethod
    def from_file(cls, path):
        try:
            return cls(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError, jwt.PyJWTError):
            raise RuntimeError("Invalid BFF identity configuration") from None

    def authenticate(self, authorization, scope):
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() != "bearer" or not value:
            raise ApiError(
                401, "token_required", challenge='Bearer realm="paperless-bff"'
            )
        try:
            key = self.keys[jwt.get_unverified_header(value).get("kid")]
            claims = jwt.decode(
                value,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except (KeyError, TypeError, jwt.PyJWTError):
            raise ApiError(
                401, "invalid_token", challenge='Bearer error="invalid_token"'
            ) from None

        scopes = claims.get("scope", "")
        if not isinstance(scopes, str) or scope not in scopes.split():
            raise ApiError(
                403,
                "insufficient_scope",
                challenge=f'Bearer error="insufficient_scope", scope="{scope}"',
            )
        token = self.tokens.get(claims["sub"])
        if token is None:
            raise ApiError(403, "identity_not_mapped")
        return Identity(claims["sub"], token)
