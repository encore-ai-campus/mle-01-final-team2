"""로그인 사용자·역할 의존성(명세 A-01, 기초 설계서 §8 로그인·역할).

- `Authorization: Bearer <Supabase 액세스 토큰>`을 검증한다. 서명은 Supabase JWKS(`/auth/v1/.well-known/jwks.json`, 지금 프로젝트는 ES256)로,
  예전 HS256 프로젝트면 `SUPABASE_JWT_SECRET`으로 본다. 발급자(`<SUPABASE_URL>/auth/v1`)·대상(`authenticated`)·만료를 확인한다.
- 역할은 서버 쪽 허용 목록(`ADMIN_EMAILS`, `ADMIN_USER_IDS`, `REVIEWER_USER_IDS`)으로 정한다(명세 §1). 클라이언트가 보낸 역할 값은 믿지 않는다.
  Supabase `profiles` 표로 옮기는 일은 표를 만든 뒤에 한다(설계서 §5 SQL, 아직 표 없음).
- 거절한 관리자 접근은 서버 로그(`jiwongak.audit`)와 감사 로그 표(`audit_logs`, allowed=false)에 남긴다(api/services/audit.py).
- 토큰이 없을 때만, 로컬 개발(`APP_ENV=local` + `APP_DEV_AUTH=1`)에서 가짜 사용자로 통과시키고 `X-Dev-Role: admin`으로 관리자를 흉내 낸다.
  토큰이 있으면 로컬에서도 검증한다. 배포 환경(APP_ENV가 local이 아님)에서는 APP_DEV_AUTH를 켜도 가짜 사용자를 만들지 않는다.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Depends, Header, Request

from ..core.config import Settings, get_settings
from ..core.errors import api_error
from . import get_audit_log

log = logging.getLogger("jiwongak.audit")
ASYMMETRIC = ["ES256", "RS256", "EdDSA"]


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    role: str  # "user" | "reviewer" | "admin"
    dev: bool = False  # 개발용 가짜 사용자면 True
    email: str | None = None


@lru_cache(maxsize=4)
def _jwks(url: str, apikey: str | None) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json", cache_keys=True, lifespan=600,
                           headers={"apikey": apikey} if apikey else None, timeout=10)


def signing_key(token: str, settings: Settings) -> tuple[object, list[str]]:
    """토큰 머리의 alg·kid로 검증 키를 고른다. 시험에서는 이 함수를 바꿔 끼운다."""
    alg = jwt.get_unverified_header(token).get("alg")
    if alg == "HS256":
        if not settings.supabase_jwt_secret:
            raise jwt.InvalidTokenError("HS256 token but no SUPABASE_JWT_SECRET")
        return settings.supabase_jwt_secret.get_secret_value(), ["HS256"]
    if alg not in ASYMMETRIC:
        raise jwt.InvalidTokenError(f"unsupported alg {alg}")
    key = settings.supabase_key.get_secret_value() if settings.supabase_key else None
    return _jwks(settings.supabase_url.rstrip("/"), key).get_signing_key_from_jwt(token).key, [alg]


def verify_token(token: str, settings: Settings) -> dict:
    key, algs = signing_key(token, settings)
    return jwt.decode(token, key, algorithms=algs, audience="authenticated", issuer=f"{settings.supabase_url.rstrip('/')}/auth/v1",
                      options={"require": ["exp", "sub", "iss", "aud"]}, leeway=30)


def get_current_user(settings: Settings = Depends(get_settings), authorization: str | None = Header(default=None),
                     x_dev_role: str | None = Header(default=None)) -> CurrentUser:
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise api_error(401, "UNAUTHENTICATED", "Bearer 토큰이 필요합니다.")
        if not settings.auth_configured:
            raise api_error(503, "AUTH_NOT_CONFIGURED", "로그인 설정(SUPABASE_URL)이 없습니다.")
        try:
            claims = verify_token(token, settings)
        except jwt.ExpiredSignatureError:
            raise api_error(401, "TOKEN_EXPIRED", "로그인이 만료되었습니다. 다시 로그인하세요.") from None
        except (jwt.PyJWKClientError, OSError) as e:
            log.warning("jwks unavailable: %s", type(e).__name__)
            raise api_error(503, "AUTH_UNAVAILABLE", "로그인 확인 서버에 닿지 않습니다.") from None
        except jwt.InvalidTokenError as e:
            log.info("invalid token: %s", type(e).__name__)
            raise api_error(401, "UNAUTHENTICATED", "로그인 정보가 올바르지 않습니다.") from None
        except (jwt.PyJWKSetError, ValueError) as e:  # 키 주소가 200으로 점검 화면(HTML)이나 빈 키 목록을 줬다
            log.warning("jwks unreadable: %s", type(e).__name__)
            raise api_error(503, "AUTH_UNAVAILABLE", "로그인 확인 서버에 닿지 않습니다.") from None
        uid, email = claims["sub"], claims.get("email")
        return CurrentUser(user_id=uid, role=settings.role_of(uid, email), email=email)
    if settings.environment == "local" and settings.dev_auth:
        return CurrentUser(user_id="local-dev", role=x_dev_role if x_dev_role in ("admin", "reviewer") else "user", dev=True)
    raise api_error(401, "UNAUTHENTICATED", "로그인이 필요합니다.")


def _target(request: Request) -> str:
    """메서드와 경로 틀(`GET /api/admin/reviews/{notice_id}`). 실제 ID와 검색어는 넣지 않는다."""
    return f"{request.method} {getattr(request.scope.get('route'), 'path', None) or 'unmatched'}"


def require_admin(request: Request, user: CurrentUser = Depends(get_current_user), audit=Depends(get_audit_log)) -> CurrentUser:
    if user.role != "admin":
        log.warning("admin_denied user=%s dev=%s", user.user_id, user.dev)  # 이메일은 남기지 않는다
        audit.denied(user.user_id, _target(request))
        raise api_error(403, "ROLE_DENIED", "관리자만 쓸 수 있습니다.")
    return user


def require_reviewer(request: Request, user: CurrentUser = Depends(get_current_user), audit=Depends(get_audit_log)) -> CurrentUser:
    """검수자와 관리자. 검수 큐를 고치고 제보를 처리하는 일만 연다. 판정에 반영하는 일과 운영 화면은 관리자만 한다."""
    if user.role not in ("reviewer", "admin"):
        log.warning("reviewer_denied user=%s dev=%s", user.user_id, user.dev)
        audit.denied(user.user_id, _target(request))
        raise api_error(403, "ROLE_DENIED", "검수자나 관리자만 쓸 수 있습니다.")
    return user
