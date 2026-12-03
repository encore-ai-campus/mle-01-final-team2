"""공고가 개인(예비창업자·일반인·학생)도 신청할 수 있는지 글에서 추정한다(기업마당처럼 신청 대상 필드가 없는 공고용).

검색 결과의 '개인 창업자 공고만' 거르기(engine.individual_ok)에만 쓰고 판정(verdict)에는 쓰지 않는다.
2026-12-03 사용자 결정(팀 검토 전). 규칙:
- YES: 자격 글·제목에 개인 신청자 낱말(예비창업자, 일반인, 대학생·재학생·졸업생, 청소년, 개인·팀, 사업자등록 없는 자)이 있다. '개인' 한 낱말은 개인기업·개인서비스업과 겹쳐 쓰지 않는다
- NO: 개인 낱말이 없고 지원 대상 분류가 기업 유형(중소기업·소상공인·사회적기업 등)이다
- None: 그 밖(모름)
"""
from __future__ import annotations

import re

YES = re.compile(r"예비\s*창업|일반인|대학생|대학\s*\(원\)\s*생|재학생|졸업생|청소년|창업\s*희망자|창업을\s*(?:희망|준비)하는\s*(?:자|분|개인)|"
                 r"개인\s*(?:또는|및|ㆍ|·|/|,)\s*팀|팀\s*(?:또는|및|ㆍ|·|/|,)\s*개인|개인\s*창작자|사업자\s*등록(?:을|이)?\s*(?:하지\s*않은|없는)\s*자")
COMPANY_TARGETS = {"중소기업", "소상공인", "사회적기업", "장애인기업", "여성기업", "제조업"}


def individual_hint(title: str | None, eligibility: str | None, target: str | None) -> str | None:
    text = f"{title or ''}\n{eligibility or ''}"
    if YES.search(text):
        return "YES"
    if (target or "").strip() in COMPANY_TARGETS:
        return "NO"
    return None
