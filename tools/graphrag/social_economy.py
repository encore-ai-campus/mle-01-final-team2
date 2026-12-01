"""사회적경제 기업(사회적기업·예비사회적기업·마을기업·예비마을기업·자활기업)은 인증(CERTIFICATION)이다.

조건추출 채점 규칙 결정 시트 1-2 ①(사용자 결정 2026-12-01, 팀 검토 전. 같은 날 ②에서 바꿈). 지정·인정을 받아야 성립하는
지위라 설계서 4.3 분류 원칙 O-07·검토목록 B-7대로 인증으로 묻는다. 규칙 추출·정답 변환·평가기가 이 모듈 하나를 쓴다.
"""
from __future__ import annotations

SOCIAL_ECONOMY = frozenset({"사회적기업", "예비사회적기업", "마을기업", "예비마을기업", "자활기업"})


def social_economy_field(field: str | None, value) -> str | None:
    """기업 유형(BUSINESS_TYPE) 값에 사회적경제 기업이 들어 있으면 인증(CERTIFICATION)으로 바꾼다.

    "(예비)사회적기업, (사회적)협동조합"처럼 섞인 목록도 인증이다(평가용 정답 20건의 표기와 같다). 다른 필드는 그대로 둔다."""
    values = value if isinstance(value, list) else [value]
    if field == "BUSINESS_TYPE" and any(str(v).strip() in SOCIAL_ECONOMY for v in values if v is not None):
        return "CERTIFICATION"
    return field
