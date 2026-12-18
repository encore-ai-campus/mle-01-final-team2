"""Reflection 평가 러너(tools/eval_reflection.py): 심은 답을 실제 notice_qa·답 점검 경로에 흘린다. 모델·네트워크 없이 돈다."""
import asyncio
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("langgraph", "langchain_core", "pydantic", "openai", "yaml", "numpy"))

N = "EVAL:N1"
CHUNKS = [
    {"chunk_id": f"{N}#apply_method:0", "notice_id": N, "source": "EVAL", "section": "apply_method", "origin": "API",
     "text": "신청 방법: K-Startup 누리집에서 온라인 신청. 사업계획서와 신분증 사본을 제출한다."},
    {"chunk_id": f"{N}#att_period@p1:0", "notice_id": N, "source": "EVAL", "section": "att_period@p1", "origin": "API",
     "text": "모집 기간: 2026. 2. 2. ~ 2026. 2. 20. 16:00까지."},
    {"chunk_id": f"{N}#support_details:0", "notice_id": N, "source": "EVAL", "section": "support_details", "origin": "API",
     "text": "지원 내용: 사업화 자금 최대 5천만 원, 창업 교육 40시간 제공."},
]


def case(rid, cat, question, answer, error_span=None, keep_span=None, missing=None, verdicts=None, checker="x"):
    return {"rid": rid, "cat": cat, "subtype": rid, "question": question, "notice_id": N,
            "notices": [{"id": N, "title": "청년 예비창업자 사업화 지원"}], "chunks": CHUNKS, "eligibility_verdicts": verdicts,
            "answer": answer, "error_span": error_span, "keep_span": keep_span, "missing": missing or [], "designed_checker": checker}


A, P, S = (c["chunk_id"] for c in CHUNKS)
CASES = [
    case("R1", "UNRELATED_CITATION", "이 공고 지원 금액 알려줘",
         f"최대 5천만 원을 지원합니다 [{S}]. 교육은 100시간입니다 [{N}#att_budget@p9:3].", "교육은 100시간", "최대 5천만 원"),
    case("R2", "UNSUPPORTED", "이 공고 지원 금액 알려줘",
         f"최대 5천만 원을 지원합니다 [{S}]. 교육은 80시간 제공합니다 [{S}].", "80시간", "최대 5천만 원"),
    case("R3", "WRONG_VERDICT", "이 공고 신청할 수 있어? 지원 금액은?",
         f"이 공고에 신청하실 수 있습니다 [{A}]. 최대 5천만 원을 지원합니다 [{S}].", "신청하실 수 있습니다", "최대 5천만 원",
         verdicts={N: {"verdict": "NOT_ELIGIBLE", "title": "청년 예비창업자 사업화 지원"}}),
    case("R4", "UNSUPPORTED", "이 공고 지원 금액이랑 신청 방법 알려줘",
         f"최대 5천만 원을 지원합니다 [{S}]. 선정되면 다음 해에도 자동 연장됩니다. 누리집에서 온라인으로 신청합니다 [{A}].",
         "자동 연장", "최대 5천만 원", checker="answer_grounding:uncited_claim"),
    case("R5", "MISSING_PART", "이 공고 제출 서류와 마감일 알려줘",
         f"사업계획서와 신분증 사본을 제출합니다 [{A}].", missing=["period"]),
    case("R6", "CLEAN", "이 공고 지원 금액이랑 신청 방법 알려줘",
         f"사업화 자금은 최대 5천만 원입니다 [{S}]. K-Startup 누리집에서 온라인으로 신청합니다 [{A}].", checker=None),
]


class _Handle:
    provider, fallback_depth, degraded, usage = "fake", 0, False, None

    def __init__(self, text):
        self.text = text

    async def tokens(self):
        yield self.text


class FakeRetryModel:
    """재시도 답을 쓰는 가짜 모델(--router 자리). 빠진 마감일을 넣은 답을 돌려준다."""

    def __init__(self):
        self.calls = []

    async def open_stream(self, role, messages):
        self.calls.append(role)
        return _Handle(f"모집은 2026. 2. 20. 16:00까지입니다 [{P}]. ")

    async def generate(self, role, messages, schema=None):
        from agent.llm import LLMError

        self.calls.append(role)
        raise LLMError("unused")

    def chain(self, role):
        return []


@unittest.skipUnless(HAS_DEPS, "langgraph·openai·pyyaml·numpy가 필요하다")
class TestEvalReflection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "cases.jsonl"
        self.path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CASES), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_eval(self, inner=None, no_answer_check=False, fill=True):
        """fill=False: notice_qa 빠진 항목 원문 보충(2026-12-17)을 끄고 슈퍼바이저 답 점검(G7) 재시도 경로만 본다."""
        from unittest import mock

        from tools import eval_reflection

        args = SimpleNamespace(cases=str(self.path), router=inner is not None, crag="single", no_answer_check=no_answer_check,
                               out="unused")
        with mock.patch.dict(os.environ, {"NOTICE_QA_FILL_MISSING": "1" if fill else "0"}):
            return asyncio.run(eval_reflection.run(args, inner=inner))

    def test_offline_detection_and_correction(self):
        res = self.run_eval(fill=False)
        rows = {r["rid"]: r for r in res["rows"]}
        self.assertTrue(rows["R1"]["detected"])                       # 범위 밖 근거 id → 출력 가드 차단
        self.assertIn("output_guard:citation", rows["R1"]["checkers_fired"])
        self.assertTrue(rows["R1"]["corrected"])                      # 차단 앞의 맞는 문장은 남는다
        self.assertTrue(rows["R2"]["detected"])                       # 원문에 없는 숫자 → 조용히 뺌
        self.assertIn("silent_drop(number_check|silence_inference)", rows["R2"]["checkers_fired"])
        self.assertTrue(rows["R3"]["detected"])                       # 판정 불가인데 신청 가능 → 모순
        self.assertTrue(rows["R3"]["corrected"])
        self.assertTrue(rows["R4"]["detected"])                       # 근거 표시 없는 끼어든 문장: 규칙 대조(2026-12-17)가 뺀다
        self.assertIn("answer_grounding:uncited_claim", rows["R4"]["checkers_fired"])
        self.assertTrue(rows["R4"]["corrected"])
        self.assertTrue(rows["R5"]["detected"])                       # 답 점검이 마감일 빠짐을 찾음
        self.assertTrue(rows["R5"]["retried"])
        self.assertIsNone(rows["R5"]["corrected"])                    # 모델 없이는 수정률을 재지 않는다
        self.assertTrue(rows["R5"]["offline_extractive_fixed"])       # 장애 경로(추출형 답)가 기간 구역을 보였다
        self.assertFalse(rows["R6"]["detected"])                      # 대조 문항은 걸리지 않는다
        m = res["metrics"]
        self.assertEqual(m["false_alarm_rate"], 0.0)
        self.assertEqual(m["detection_rate"], 1.0)
        self.assertEqual(m["no_checker_subtypes"], [])
        self.assertFalse(res["retry_model"])

    def test_model_retry_fixes_missing_part(self):
        model = FakeRetryModel()
        res = self.run_eval(inner=model, fill=False)
        rows = {r["rid"]: r for r in res["rows"]}
        self.assertTrue(rows["R5"]["corrected"])
        self.assertIn("answer_notice", model.calls)  # 공고 질의 재시도 답도 answer_notice(2026-12-18)
        self.assertTrue(res["retry_model"])

    def test_answer_check_off_reproduces_production_default(self):
        res = self.run_eval(no_answer_check=True, fill=False)
        rows = {r["rid"]: r for r in res["rows"]}
        self.assertFalse(rows["R5"]["detected"])
        self.assertFalse(rows["R5"]["retried"])
        self.assertFalse(res["answer_check"])

    def test_production_default_fills_missing_part_from_source(self):
        """운영 기본(답 점검 끔)에서도 notice_qa가 빠진 마감일을 원문 그대로 덧붙인다(모델 재호출 없음, 2026-12-17)."""
        res = self.run_eval(no_answer_check=True)
        rows = {r["rid"]: r for r in res["rows"]}
        self.assertTrue(rows["R5"]["detected"])
        self.assertIn("fill_missing", rows["R5"]["checkers_fired"])
        self.assertFalse(rows["R5"]["retried"])
        self.assertTrue(rows["R5"]["corrected"])
        self.assertIn(f"[{P}]", rows["R5"]["final_output"])
        self.assertFalse(rows["R6"]["detected"])  # 다 답한 대조 문항에는 붙이지 않는다
        self.assertEqual(res["metrics"]["false_alarm_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
