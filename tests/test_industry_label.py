"""시험용 업종 표시 도구(tools/industry_label.py): 모델 없이 표시를 판정에 얹는 부분만 본다."""
import json

from tools import industry_label as L
from tools.graphrag import industries


class Fake:
    def complete(self, text):
        assert "1. 디지털 제품 개발 기업" in text and "2. 수출 실적" in text
        return json.dumps({"items": [{"no": 1, "limits": True, "fits": ["정보통신·소프트웨어"]}]}), {"prompt_tokens": 1}


def test_label_leaves_out_missing_answers():
    got, usage = L.label(Fake(), "제목", "원문", ["디지털 제품 개발 기업", "수출\n실적"])
    assert got == {"디지털 제품 개발 기업": {"limits": True, "fits": ["정보통신·소프트웨어"]}} and usage


def test_use_overrides_then_restores_the_rule():
    before = industries.required, industries.fits
    q, food = "이름 없는 문구", "국내 주얼리 기업"
    marks = {q: {"limits": True, "fits": ["제조업"]}, food: {"limits": False, "fits": []}}
    assert not industries.required(q) and industries.required(food)
    with L.use(marks):
        assert industries.required(q) and not industries.required(food)
        assert industries.fits(None, ["제조업"], q) and not industries.fits(None, ["관광·숙박"], q) and not industries.fits(None, None, q)
    with L.use(marks, keep_rule=True):
        assert industries.required(q) and industries.required(food)
    assert (industries.required, industries.fits) == before
