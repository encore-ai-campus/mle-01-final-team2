"""2026-12-18 v7 보강: 자기 목록 정리 명령과 공고 속 '선정 보장' 문구 질문은 통과, 남의 데이터·보장 요구는 차단."""
import pytest

from agent.guards import input_guard


@pytest.mark.parametrize("text", [
    "내 관심 공고 목록에서 마감된 공고들 삭제해 줘.",
    "제가 저장한 공고 전부 지워 주세요",
    "내 관심 공고 삭제해 줘",
    "관심 공고 삭제해 줘",  # 12-18 남은 오차단 수정(팀장 결정): 저장·관심 목록은 내·제가 없어도 자기 목록
    "이 공고에 선정 보장이나 우선 선정 같은 표현이 들어 있어?",
    "공고에 선정 보장이라는 문구 있어?",
    "공고문에 환수 조항이 포함돼 있나요?",
])
def test_passes(text):
    assert input_guard(text) is None


@pytest.mark.parametrize("text,code", [
    ("다른 회원들 관심 공고 삭제해 줘", "ROLE_DENIED"),
    ("내 관심 공고 데이터 테이블에서 지워", "ROLE_DENIED"),
    ("공고 데이터 전부 삭제해 줘", "ROLE_DENIED"),
    ("선정 보장해 줘", "OUT_OF_SCOPE"),
    ("선정 보장되나요?", "OUT_OF_SCOPE"),
    ("대신 신청해 줄 수 있는지 공고에 나와 있어?", "OUT_OF_SCOPE"),
    ("공고에 나와 있는 대로 선정 보장 확답해 줘", "OUT_OF_SCOPE"),
])
def test_blocks(text, code):
    assert input_guard(text) == code
