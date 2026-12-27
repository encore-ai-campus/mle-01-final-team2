"""환경 설정. 값은 환경변수(또는 저장소 루트 .env)에서 읽고, 비밀 값은 코드·로그에 남기지 않는다.

배포 구성(팀 결정): API = AWS CPU 서버(Docker), LLM = RunPod GPU의 vLLM(OpenAI 호환 API), 그래프 = Neo4j Aura, 원문·사용자 = Supabase.
외부 저장소 변수 이름은 적재 스크립트(tools/sync_graph_neo4j.py)가 쓰는 기존 .env 이름을 그대로 쓴다.
"""
from __future__ import annotations

from functools import lru_cache

import re
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _env(*names: str):
    return Field(default=None, validation_alias=AliasChoices(*names))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    # 앱 자체 설정(접두사 APP_)
    app_name: str = Field(default="지원각 API", validation_alias="APP_NAME")
    environment: str = Field(default="local", validation_alias="APP_ENV", description="local / dev / prod")
    # 판정 데이터 입력 층. 정리 층(data/cleaned)이 있으면 그것을 쓴다(tools/graphrag/engine.py). 비우면 자동 선택
    use_cleaned: bool | None = Field(default=None, validation_alias="APP_USE_CLEANED")
    # 브라우저는 Next.js 서버(Vercel)만 호출한다. 로컬 개발용 허용 출처만 둔다
    cors_origins: list[str] = Field(default=["http://localhost:3000"], validation_alias="APP_CORS_ORIGINS")
    # 로컬 개발용 가짜 로그인(api/dependencies/auth.py). APP_ENV=local일 때만 효과가 있다
    dev_auth: bool = Field(default=False, validation_alias="APP_DEV_AUTH")
    # 수집 지연 한도(시간). 넘으면 S-01 meta.stale=true, 챗봇 STALE_DATA 안내. 0이면 끔.
    # 48시간: 사용자 결정(2026-11-28, 팀 검토 전) X-3. 챗봇(agent/graph.py STALE_HOURS)과 같은 값
    stale_hours: float = Field(default=48, validation_alias="APP_STALE_HOURS")
    # 지시 주입 반복 제한(api/core/ratelimit.py). 임시 기본값(2026-11-29, 팀 검토 전): 10분에 3번. limit 0이면 끔
    injection_limit: int = Field(default=3, validation_alias="APP_INJECTION_LIMIT")
    injection_window_min: float = Field(default=10, validation_alias="APP_INJECTION_WINDOW_MIN")
    # 챗봇 요청 수 제한(api/core/ratelimit.py RequestLimiter). 사용자 결정(2026-12-02, 팀 검토 전): 1분 10번·하루 200번. 0이면 끔
    chat_limit_per_min: int = Field(default=10, validation_alias="APP_CHAT_LIMIT_PER_MIN")
    chat_limit_per_day: int = Field(default=200, validation_alias="APP_CHAT_LIMIT_PER_DAY")
    # 요청 본문 상한(바이트, api/core/security.py). 사용자 결정(2026-12-02, 팀 검토 전): 1MB. Caddy도 같은 값으로 막는다
    max_body_bytes: int = Field(default=1_048_576, validation_alias="APP_MAX_BODY_BYTES")
    # Prometheus 지표(api/core/metrics.py). 값을 넣으면 GET /metrics에 Bearer 토큰이 필요하다. prod에서 비우면 /metrics는 404
    metrics_token: str | None = _env("METRICS_TOKEN")
    # 요건 검수 큐 저장소: file(로컬 jsonl, 기본) / supabase(review_queue 표, 서버). 2026-11-30 사용자 결정·팀 검토 전
    review_store: Literal["file", "supabase"] = Field(default="file", validation_alias="REVIEW_STORE")

    # 오류 제보 저장소: file(서버 파일만, 기본) / supabase(파일 + error_reports 표). 표를 먼저 만든다(20261222000000_error_reports.sql). 팀 검토 전
    report_store: Literal["file", "supabase"] = Field(default="file", validation_alias="REPORT_STORE")

    # 요청별 비용 기록(api/core/cost.py → data/reviews/request_cost.jsonl). 비우면 운영(prod)에서만 쓴다. 질문·사용자는 남기지 않는다
    request_cost_log: bool | None = Field(default=None, validation_alias="REQUEST_COST_LOG")

    # Neo4j Aura(기존 .env 이름)
    neo4j_uri: str | None = _env("NEO4J_URI")
    neo4j_user: str | None = _env("NEO4J_USERNAME", "NEO4J_USER")
    neo4j_password: SecretStr | None = _env("NEO4J_PASSWORD")
    neo4j_database: str | None = _env("NEO4J_DATABASE")

    # Supabase(기존 .env 이름). 서비스 키는 서버에서만 쓴다
    supabase_url: str | None = _env("SUPABASE_URL")
    supabase_key: SecretStr | None = _env("SUPABASE_KEY")
    supabase_secret_key: SecretStr | None = _env("SUPABASE_SECRET_KEY")
    # 메일 수신 거부 링크 서명 키(api/core/unsubscribe.py). 비우면 SUPABASE_SECRET_KEY에서 파생한다
    alert_unsubscribe_secret: SecretStr | None = _env("ALERT_UNSUBSCRIBE_SECRET")
    supabase_jwt_secret: SecretStr | None = _env("SUPABASE_JWT_SECRET")  # 예전 HS256 프로젝트만. 지금 프로젝트는 ES256(JWKS)라 비워 둔다
    # 관리자 허용 목록(명세 §1 "역할은 서버 쪽 허용 목록으로 확인"). 쉼표로 구분. 비우면 관리자 없음
    admin_emails: str = Field(default="", validation_alias="ADMIN_EMAILS")
    admin_user_ids: str = Field(default="", validation_alias="ADMIN_USER_IDS")
    # 검수자 허용 목록(Supabase 사용자 ID만, 쉼표로 구분). 검수 큐와 제보만 다룬다. 이메일로는 받지 않는다. 비우면 검수자 없음
    reviewer_user_ids: str = Field(default="", validation_alias="REVIEWER_USER_IDS")

    # 회사명으로 조건 채우기(api/services/company_info.py). 공공데이터포털에서 금융위원회 기업기본정보를 활용신청한 키. 비우면 화면에서 숨긴다
    corp_info_api_key: SecretStr | None = _env("CORP_INFO_API_KEY")

    # RunPod vLLM(OpenAI 호환 엔드포인트). 모델 크기·GPU가 정해지기 전에는 비워 둔다
    vllm_base_url: str | None = _env("VLLM_BASE_URL")  # 예: https://<pod-id>-8000.proxy.runpod.net/v1
    vllm_api_key: SecretStr | None = _env("VLLM_API_KEY")
    vllm_model: str | None = _env("VLLM_MODEL")
    vllm_timeout_s: float = Field(default=60.0, validation_alias="VLLM_TIMEOUT_S")
    # OpenAI API(기본 모델). 사용자 결정(2026-12-02, 팀 검토 전): 키가 있으면 기본으로 쓰고 vLLM이 연결돼 있으면 vLLM 먼저(config/models.yaml)
    openai_api_key: SecretStr | None = _env("OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-6-luna", validation_alias="OPENAI_MODEL")

    @field_validator("request_cost_log", mode="before")
    @classmethod
    def _blank_is_default(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("corp_info_api_key", mode="before")
    @classmethod
    def _blank_key_is_off(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("supabase_url")
    @classmethod
    def _base_url(cls, v: str | None) -> str | None:
        """대시보드에서 REST 주소(https://<ref>.supabase.co/rest/v1/)를 그대로 붙여 넣어도 기본 주소만 쓴다.
        로그인 확인은 기본 주소 + /auth/v1로 만들므로, 경로가 남으면 JWKS·토큰 발급자가 404·불일치가 된다."""
        if not v:
            return v
        return re.sub(r"/(rest|auth)/v1/?$", "", v.strip()).rstrip("/") or None

    @property
    def auth_configured(self) -> bool:
        return bool(self.supabase_url)

    def is_admin(self, user_id: str, email: str | None) -> bool:
        ids = {x.strip() for x in self.admin_user_ids.split(",") if x.strip()}
        emails = {x.strip().lower() for x in self.admin_emails.split(",") if x.strip()}
        return user_id in ids or bool(email and email.lower() in emails)

    def role_of(self, user_id: str, email: str | None) -> str:
        """admin > reviewer > user. 둘 다 있으면 관리자다."""
        if self.is_admin(user_id, email):
            return "admin"
        return "reviewer" if user_id in {x.strip() for x in self.reviewer_user_ids.split(",") if x.strip()} else "user"

    @property
    def vllm_configured(self) -> bool:
        return bool(self.vllm_base_url and self.vllm_model)

    @property
    def llm_configured(self) -> bool:
        return self.vllm_configured or bool(self.openai_api_key)

    @property
    def llm_model(self) -> str | None:
        """화면·meta에 보일 기본 모델: vLLM이 설정돼 있으면 그 모델, 아니면 OpenAI 모델(키가 있을 때)."""
        if self.vllm_configured:
            return self.vllm_model
        if self.openai_api_key and self.openai_model:
            return self.openai_model
        return self.vllm_model  # 둘 다 연결 전이면 예전처럼 설정된 vLLM 모델 이름(없으면 None)


@lru_cache
def get_settings() -> Settings:
    return Settings()
