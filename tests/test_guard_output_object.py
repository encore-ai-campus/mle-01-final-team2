"""'받을 수 있습니다'는 무엇을 받는지로 가른다(2026-12-24). 지원금·지원·선정이면 결과 약속, 가점·서류·상담이면 안내다."""
import pytest

from agent.guards import sentence_guard


@pytest.mark.parametrize("text", [
    "여성기업 확인서를 내면 가점 2점을 받을 수 있습니다.",
    "특허가 있으면 가점을 받으실 수 있어요.",
    "사업자등록증명은 세무서에서 교부받을 수 있습니다.",
    "온라인에서 소상공인 확인서를 받을 수 있습니다.",
    "신청 전에 주관 기관에서 상담을 받을 수 있습니다.",
    "전화로 문의하시면 안내를 받으실 수 있습니다.",
])
def test_guidance_object_passes(text):
    assert sentence_guard(text, set(), False) is None


@pytest.mark.parametrize("text", [
    "지원금 3천만 원을 받을 수 있습니다.",
    "신청만 하면 지원받을 수 있습니다.",
    "가점이 있으니 지원금을 받으실 수 있습니다.",
    "가점 3점을 받을 수 있으니 무조건 붙습니다.",
    "가점은 확실히 받을 수 있습니다.",
    "선정 안내를 받으실 수 있습니다.",
    "상담을 받을 수 있습니다. 지원금도 받을 수 있습니다.",
])
def test_outcome_object_still_blocked(text):
    assert sentence_guard(text, set(), False) == "forbidden"
