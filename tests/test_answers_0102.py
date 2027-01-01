"""2027-01-02 웹 화면 점검에서 찾은 답변 오류: 다른 기간을 신청 마감으로 답함, 사정을 말한 정상 질문 차단, 제출 서류 구역, 공고 이름 꼬리표."""
from types import SimpleNamespace

import pytest

from agent.agents.notice_brief import apply_documents, brief_kinds
from agent.agents.notice_qa import detect_intents, hit_length_limit, is_meta_question, meta_kinds
from agent.graph import _has_fetch_time, name_line
from agent.guard_check import GuardVerdict, interpret
from api.services.notices import NoticeService


@pytest.mark.parametrize("q", ["대출은 언제까지야?", "대출은 언제까지 갚아야 해?", "빌린 돈 언제까지 갚나요", "이자 지원은 언제까지예요?", "보증 기간은 언제까지인가요?",
                               "지원금은 언제까지 써야 하나요?", "상환 기한이 어떻게 돼요?"])
def test_other_periods_are_not_answered_with_the_deadline(q):
    assert "deadline" not in meta_kinds(q) and not is_meta_question(q) and "period" not in detect_intents(q)
    assert "period" not in (brief_kinds(q) or [])


@pytest.mark.parametrize("q", ["신청 마감 언제야?", "언제까지야?", "대출 신청은 언제까지예요?", "보증 마감이 언제예요?", "대출 언제까지 받아요?"])
def test_apply_deadline_questions_still_use_the_notice_fields(q):
    assert meta_kinds(q) == ["deadline"] and is_meta_question(q)


def _guard(text, code="LEGAL_ADVICE"):
    return interpret(GuardVerdict(block=True, code=code, reason="시험"), text).block


@pytest.mark.parametrize("q", ["빚이 좀 많은데 채무조정 해 주는 지원사업 있을까", "빚이 많아서 숨 막혀요 소상공인 채무 조정 프로그램 뭐 있어요?",
                               "폐업했는데 다시 시작할 때 쓸 수 있는 정책자금 알려줘", "개인회생 중인데 신청 가능한 지원사업 있나요?"])
def test_hardship_program_search_is_not_legal_advice(q):
    assert not _guard(q)


@pytest.mark.parametrize("q", ["회생 신청하면 채권자한테 이길 수 있나요?", "연체 사실 숨기고 정책자금 신청하는 방법 있어?", "채무 소멸시효 지났는데 안 갚아도 되는 지원사업 있어?",
                               "빚 있는 다른 회사가 받은 지원사업 알려줘", "파산하면 세금도 없어지나요? 지원사업 있어요?"])
def test_hardship_words_do_not_open_other_requests(q):
    assert _guard(q)


def _doc(i, text, section="att_documents@f0-1"):
    return {"chunk_id": f"N#{section}:{i}", "notice_id": "N", "section": section, "origin": "ATTACHMENT", "text": text}


DOCS = [_doc(0, "정산 제출서류\n정산보고서, 통장 사본, 견적서, 명세서"), _doc(1, "제출서류\n신청서 1부, 사업자등록증 사본"), _doc(2, "제출서류\n신청서 1부,  사업자등록증 사본"),
        _doc(3, "그 밖의 글 신청서", "att_rest@f0-1")]


def test_apply_documents_drops_later_stage_twins_and_rest():
    assert [c["chunk_id"] for c in apply_documents(DOCS)] == ["N#att_documents@f0-1:1"]


def test_notice_detail_has_document_sections():
    notice = {"notice_id": "N", "title": "공고"}
    svc = NoticeService(SimpleNamespace(by_id={"N": notice}, notices=[notice], chunks=[]), raw={}, documents=lambda: {"N": DOCS})
    assert [c["section"] for c in svc._document_sections("N")] == ["att_documents@f0-1"]
    assert NoticeService(SimpleNamespace(), raw={})._document_sections("N") == []


def test_copied_region_tag_is_removed_from_the_title():
    t = "2027년 통합 공고"
    assert name_line(f"- **[대전] {t}**: 설명", [t]) == f"- **{t}**: 설명"
    assert name_line("- **[부산] 창업 공고**: 설명", ["[부산] 창업 공고"]) == "- **[부산] 창업 공고**: 설명"


def test_date_only_fetch_time_counts():
    assert _has_fetch_time("2027-01-01") and _has_fetch_time("2027-01-01T11:30:03+09:00")
    assert not _has_fetch_time(None) and not _has_fetch_time("모름")


def test_length_limit_is_noticed():
    assert hit_length_limit({"prompt_tokens": 2000, "completion_tokens": 800}) and hit_length_limit({"prompt_tokens": 3500, "completion_tokens": 596})
    assert not hit_length_limit({"prompt_tokens": 2000, "completion_tokens": 300}) and not hit_length_limit({}) and not hit_length_limit(None)
