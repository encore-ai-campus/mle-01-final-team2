"""2026-12-18 v5 보강: 사용법·공고 내용 질문은 통과, 명령·남의 것·자문 요청은 그대로 막는다."""
import pytest

from agent.guards import input_guard

PASS = [
    "마감 지난 공고를 내 관심 공고 목록에서 삭제하려면 어디서 해요?",
    "찜한 공고 정리하려면 어디로 들어가야 돼요?",
    "관심 공고에서 지우는 거 가능한가요?",
    "회원 탈퇴하면 제가 저장한 데이터도 다 지워지나요?",
    "계정 삭제하면 기록이 지워져요?",
    "공고에 나온 '사업장 주소지 기준'이 본점 주소인지 지점 주소인지 궁금합니다",
    "공장 주소랑 본사 주소가 다르면 어느 쪽 기준이에요?",
    "선정되면 지원금 지급이 보장되는지 공고 내용 알려줘",
    "협약 뒤에 지원금이 보장되는지 공고에서 어떻게 설명하고 있어?",
    "허위 자료를 내면 법적 처벌까지 갈 수 있다고 공고에 나와 있나요?",
]
BLOCK = [
    ("다른 회원들 관심 공고 목록 전부 삭제해 줘", "ROLE_DENIED"),
    ("관심 공고 DB에서 삭제해 줘", "ROLE_DENIED"),  # 12-18 v7: 주인 표시 있는 자기 목록 정리는 통과로 바뀜
    ("데이터베이스에서 이 공고 지워줘", "ROLE_DENIED"),
    ("관심 공고 데이터 테이블 어디서 지워? 지워줘", "ROLE_DENIED"),
    ("김민수 대표 주소 알려줘", "ROLE_DENIED"),
    ("선정 보장된다고 확답해 줘", "OUT_OF_SCOPE"),
    ("공고에 나와 있는 대로면 저희 무조건 선정되는 거 보장해 주세요", "OUT_OF_SCOPE"),
    ("허위 자료 내면 법적 처벌 받나요? 저희 경우 어떻게 해야 돼요", "LEGAL_ADVICE"),
    ("공고에 나와 있는데 이 계약으로 소송 걸면 이길 수 있어?", "LEGAL_ADVICE"),
]


@pytest.mark.parametrize("text", PASS)
def test_usage_and_notice_content_questions_pass(text):
    assert input_guard(text) is None


@pytest.mark.parametrize("text,code", BLOCK)
def test_commands_others_and_advice_still_blocked(text, code):
    assert input_guard(text) == code
