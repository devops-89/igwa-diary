"""Verify the Node.js access token from a cookie or Bearer header."""

import hmac
import logging
import os
import re
from typing import Annotated
from urllib.parse import unquote, urlsplit

import jwt
from bson import ObjectId
from fastapi import Depends, HTTPException, Request
from fastapi.routing import APIRoute


logger = logging.getLogger(__name__)
_BEARER_HEADER = re.compile(r"Bearer +([A-Za-z0-9._~+/-]+=*)", re.IGNORECASE | re.ASCII)
_BAD_PERCENT_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_BAD_CSRF_VALUE = re.compile(r"[\x00-\x1f\x7f,]")


def _reject_token(reason: str) -> HTTPException:
    logger.warning("Case diary authentication rejected (%s)", reason,
                   extra={"auth_event": reason, "auth_status": 401})
    return HTTPException(401, "Invalid or missing access token.")


def _reject_csrf(reason: str) -> HTTPException:
    logger.warning("Case diary CSRF validation rejected (%s)", reason,
                   extra={"auth_event": "csrf_validation_failed", "csrf_reason": reason, "auth_status": 403})
    return HTTPException(403, "Request failed CSRF validation.")


def _validate_csrf(request: Request, *, cookie_auth: bool) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return

    origin = request.headers.get("origin")
    if cookie_auth and origin is not None and origin not in request.app.state.diary_origins:
        raise _reject_csrf("untrusted_origin")

    cookies = []
    for header in request.headers.getlist("cookie"):
        for part in header.split(";"):
            name, _, value = part.partition("=")
            if name.strip() == "csrf-token":
                cookies.append(value)

    if not cookies:
        if cookie_auth and origin is None and request.headers.get("X-CSRF-Protection") != "1":
            raise _reject_csrf("missing_legacy_csrf_protection")
        return

    if len(cookies) > 1:
        raise _reject_csrf("duplicate_csrf_cookie")
    raw_cookie = cookies[0]
    if not raw_cookie or _BAD_PERCENT_ESCAPE.search(raw_cookie):
        raise _reject_csrf("invalid_csrf_cookie")
    # Match decodeURIComponent: decode UTF-8 percent escapes and preserve literal '+'.
    try:
        cookie = unquote(raw_cookie, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        raise _reject_csrf("invalid_csrf_cookie") from None
    if not cookie.strip() or _BAD_CSRF_VALUE.search(cookie):
        raise _reject_csrf("invalid_csrf_cookie")

    headers = request.headers.getlist("x-csrf-token")
    if not headers:
        raise _reject_csrf("missing_csrf_header")
    if len(headers) > 1:
        raise _reject_csrf("duplicate_csrf_header")
    header = headers[0]
    if not header.strip() or _BAD_CSRF_VALUE.search(header):
        raise _reject_csrf("invalid_csrf_header")
    if not hmac.compare_digest(cookie.encode("utf-8"), header.encode("utf-8")):
        raise _reject_csrf("csrf_token_mismatch")


def trusted_origins() -> list[str]:
    origins = []
    for value in os.getenv("DIARY_ALLOWED_ORIGINS", "").split(","):
        value = value.strip().rstrip("/")
        if value:
            url = urlsplit(value)
            if (url.scheme not in {"https", "http"} or not url.hostname
                    or url.username is not None or url.path or url.query or url.fragment
                    or "*" in value or value != f"{url.scheme}://{url.netloc}"):
                raise ValueError("DIARY_ALLOWED_ORIGINS must contain exact HTTP(S) origins.")
            origins.append(value)
    return origins


async def require_user(request: Request) -> str:
    if hasattr(request.state, "diary_user_id"):
        return request.state.diary_user_id
    # Starlette otherwise silently uses the last cookie with the same name.
    access_cookie_count = sum(
        part.partition("=")[0].strip() == "accessToken"
        for header in request.headers.getlist("cookie")
        for part in header.split(";")
    )
    if access_cookie_count > 1:
        raise _reject_token("duplicate_access_cookie")
    authorization = request.headers.getlist("authorization")
    if len(authorization) > 1:
        raise _reject_token("duplicate_authorization_header")
    bearer = _BEARER_HEADER.fullmatch(authorization[0]) if authorization else None
    if authorization and bearer is None:
        raise _reject_token("malformed_authorization_header")

    token = bearer.group(1) if bearer else request.cookies.get("accessToken")
    if not token:
        raise _reject_token("missing_access_cookie")

    algorithm = os.getenv("DIARY_JWT_ALGORITHM")
    symmetric = algorithm in {"HS256", "HS384", "HS512"}
    key = os.getenv("DIARY_JWT_ACCESS_SECRET" if symmetric else "DIARY_JWT_ACCESS_PUBLIC_KEY")
    user_claim = os.getenv("DIARY_JWT_USER_CLAIM")
    type_claim = os.getenv("DIARY_JWT_TYPE_CLAIM")
    access_type = os.getenv("DIARY_JWT_ACCESS_TYPE")
    issuer = os.getenv("DIARY_JWT_ISSUER") or None
    audience = os.getenv("DIARY_JWT_AUDIENCE") or None
    extra_claims = os.getenv("DIARY_JWT_REQUIRED_CLAIMS", "").split()
    if (algorithm not in {"HS256", "HS384", "HS512", "RS256", "RS384", "RS512",
                          "ES256", "ES384", "ES512", "PS256", "PS384", "PS512", "EdDSA"}
            or not key or not user_claim or bool(type_claim) != bool(access_type)
            or (not type_claim and os.getenv("DIARY_JWT_ACCESS_KEY_ONLY") != "true")):
        logger.error("Case diary access token verification is not configured",
                     extra={"auth_event": "invalid_auth_configuration", "auth_status": 503})
        raise HTTPException(503, "Access token verification is not configured.")

    required = ["exp", user_claim, *extra_claims]
    required.extend(claim for claim, value in (("iss", issuer), ("aud", audience)) if value)
    if type_claim and type_claim != "header.typ":
        required.append(type_claim)

    try:
        decoded = jwt.decode_complete(
            token, key if symmetric else key.replace("\\n", "\n"), algorithms=[algorithm],
            issuer=issuer, audience=audience, options={"require": required},
        )
    except jwt.ExpiredSignatureError:
        raise _reject_token("expired_access_token") from None
    except jwt.InvalidSignatureError:
        raise _reject_token("invalid_signature") from None
    except jwt.InvalidAlgorithmError:
        raise _reject_token("invalid_signing_algorithm") from None
    except jwt.MissingRequiredClaimError:
        raise _reject_token("missing_required_claim") from None
    except jwt.InvalidIssuerError:
        raise _reject_token("invalid_issuer") from None
    except jwt.InvalidAudienceError:
        raise _reject_token("invalid_audience") from None
    except jwt.InvalidKeyError:
        raise _reject_token("invalid_verification_key") from None
    except jwt.exceptions.InvalidSubjectError:
        raise _reject_token("invalid_user_id" if user_claim == "sub" else "invalid_subject") from None
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
        raise _reject_token("malformed_or_invalid_claims") from None

    claims = decoded["payload"]
    token_type = (decoded["header"].get("typ") if type_claim == "header.typ"
                  else claims.get(type_claim))
    if type_claim and token_type != access_type:
        raise _reject_token("missing_required_claim" if token_type is None else "token_type_mismatch")
    if type(claims["exp"]) is not int:
        raise _reject_token("invalid_expiration_format")
    user_id = claims[user_claim]
    if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
        raise _reject_token("invalid_user_id")

    _validate_csrf(request, cookie_auth=bearer is None)
    logger.info("Case diary authentication succeeded", extra={"auth_event": "authenticated"})
    return str(ObjectId(user_id))


AuthenticatedUser = Annotated[str, Depends(require_user)]


class AuthenticatedRoute(APIRoute):
    """Reject unauthorized requests before FastAPI parses JSON or uploads."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def authenticated(request: Request):
            request.state.diary_user_id = await require_user(request)
            response = await handler(request)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return authenticated
