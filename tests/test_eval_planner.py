"""Planner 평가 러너(tools/eval_planner.py): 실제 슈퍼바이저 그래프 + 기록용 가짜 하위 에이전트. 모델·네트워크·로컬 데이터 없이 돈다."""
import asyncio
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("langgraph", "langchain_core", "pydantic"))

CASES = [
    {"pid": "P1", "cat": "JUDGE_QA", "question": "업력 3년 대구 제조업인데 받을 수 있는 R&D 공고와 마감일 알려줘",
     "notice": False, "profile": False, "expected": ["eligibility", "notice_qa"], "scope": "carry",
     "conditions": [{"field": "business_age_years", "value": 3, "text": "업력 3년"},
                    {"field": "industry", "value": "제조업", "text": "제조업"}]},
    {"pid": "P2", "cat": "NOTICE_JUDGE_QA", "question": "만 31세 예비창업자인데 이 사업 지원할 수 있어? 그리고 마감 언제야?",
     "notice": True, "profile": False, "expected": ["eligibility", "notice_qa"], "scope": "notice",
     "conditions": [{"field": "founder_age", "value": 31, "text": "만 31세"},
                    {"field": "pre_founder", "value": True, "text": "예비창업자"}]},
    {"pid": "P3", "cat": "JUDGE", "question": "제주에서 3년 된 게스트하우스 운영자도 받을 수 있는 사업 있어?",
     "notice": False, "profile": False, "expected": ["eligibility"], "scope": "none",
     "conditions": [{"field": "business_age_years", "value": 3, "text": "3년 된"}]},
]


class FakeRouteRouter:
    """route 역할만 흉내 낸다: 입력 가드 2층(GuardVerdict)은 통과, 계획 분류(RoutePlan)는 정해 둔 에이전트.
    calls에는 계획 분류 호출만 남긴다."""

    def __init__(self, agents):
        self.agents, self.calls = agents, []

    async def generate(self, role, messages, schema=None):
        name = getattr(schema, "__name__", "")
        if name == "GuardVerdict":
            return SimpleNamespace(parsed=schema(block=False, code="NONE"), text="", provider="fake")
        if name == "RoutePlan":
            self.calls.append(role)
            return SimpleNamespace(parsed=schema(agents=self.agents, reason="fake"), text="", provider="fake")
        from agent.llm import LLMError

        raise LLMError("이 시험에서는 route 말고 쓰지 않는다")


def _args(path, router=False, llm_all=False):
    return SimpleNamespace(cases=str(path), router=router, llm_all=llm_all, out="unused")


@unittest.skipUnless(HAS_DEPS, "langgraph·langchain_core·pydantic이 필요하다")
class TestEvalPlanner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "questions.jsonl"
        self.path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CASES), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_eval(self, router=None, llm_all=False):
        from tools import eval_planner

        return asyncio.run(eval_planner.run(_args(self.path, router is not None, llm_all), router=router))

    def test_rule_plan_scope_and_conditions(self):
        res = self.run_eval()
        rows = {r["pid"]: r for r in res["rows"]}
        self.assertEqual(rows["P1"]["plan"], ["eligibility", "notice_qa"])
        self.assertEqual(rows["P1"]["method"], "rule")
        self.assertTrue(rows["P1"]["scope_ok"])  # 판정 → 공고 질의 범위 = 불가 아닌 공고
        qa = next(r for r in rows["P1"]["requests"] if r["agent"] == "notice_qa")
        self.assertEqual(qa["notice_ids"], ["EVAL:A", "EVAL:C"])
        self.assertTrue(rows["P2"]["scope_ok"])  # 공고 상세 = 그 공고
        self.assertIsNone(rows["P3"]["scope_ok"])
        hits = {(c["field"], c["text"]): c for r in res["rows"] for c in r["condition_hits"]}
        self.assertTrue(hits[("business_age_years", "업력 3년")]["structured_carried"])
        self.assertFalse(hits[("industry", "제조업")]["structured_carried"])  # 업종 칸 없음
        self.assertFalse(hits[("industry", "제조업")]["has_extractor"])
        self.assertTrue(hits[("founder_age", "만 31세")]["structured_carried"])
        self.assertTrue(hits[("business_age_years", "3년 된")]["structured_carried"])  # 12-17 추출 규칙에 추가한 말투
        self.assertTrue(all(c["text_carried"] for r in res["rows"] for c in r["condition_hits"]))
        m = res["metrics"]
        self.assertEqual(m["plan_accuracy"], 1.0)
        self.assertEqual(m["scope_accuracy"], 1.0)
        self.assertEqual(m["conditions_by_field"]["industry"]["structured"], 0.0)
        self.assertEqual(res["mode"], "rule")

    def test_router_used_only_when_rule_is_unsure(self):
        from tools import eval_planner

        case = {"pid": "P9", "cat": "NOTICE_JUDGE_QA", "question": "이거 어때?", "notice": True, "profile": False,
                "expected": ["notice_qa"], "scope": "notice", "conditions": []}
        router = FakeRouteRouter(["notice_qa"])
        res = asyncio.run(eval_planner.plan_one(case, lambda q: False, None, router))
        self.assertEqual(res["method"], "llm")
        self.assertEqual(res["plan"], ["notice_qa"])
        self.assertEqual(router.calls, ["route"])
        self.assertTrue(eval_planner.scope_ok(case, res))

    def test_llm_all_skips_rules(self):
        router = FakeRouteRouter(["notice_qa", "eligibility"])  # 순서는 슈퍼바이저가 판정 먼저로 맞춘다
        res = self.run_eval(router=router, llm_all=True)
        self.assertEqual({r["method"] for r in res["rows"]}, {"llm"})
        self.assertEqual(res["rows"][0]["plan"], ["eligibility", "notice_qa"])
        self.assertEqual(res["mode"], "llm_all")
        self.assertEqual(len(router.calls), len(CASES))

    def test_graph_scope_with_notice_detail(self):
        from tools import eval_planner

        case = {"pid": "P8", "cat": "GRAPH_QA", "question": "이 공고랑 같은 기관에서 낸 다른 모집 공고의 지원 금액도 알려줘",
                "notice": True, "profile": False, "expected": ["graph_query", "notice_qa"], "scope": "graph", "conditions": []}
        res = asyncio.run(eval_planner.plan_one(case, lambda q: False, None))
        self.assertEqual(res["plan"], ["graph_query", "notice_qa"])
        # 그래프 결과가 화면 공고보다 우선한다(12-17 P027 수정)
        qa = next(r for r in res["requests"] if r["agent"] == "notice_qa")
        self.assertEqual(qa["notice_ids"], ["EVAL:G1", "EVAL:G2"])
        self.assertTrue(eval_planner.scope_ok(case, res))

    def test_score_counts_misses(self):
        from tools.eval_planner import score

        rows = [{"pid": "A", "cat": "JUDGE", "question": "q", "expected": ["eligibility"], "plan": ["notice_qa"], "method": "llm",
                 "scope": "none", "scope_ok": None, "asked": False, "requests": [],
                 "condition_hits": [{"field": "region", "text": "대구", "text_carried": True, "structured_carried": False,
                                     "has_extractor": True}]}]
        m = score(rows)
        self.assertEqual(m["plan_accuracy"], 0.0)
        self.assertEqual(m["plan_misses"][0]["got"], ["notice_qa"])
        self.assertEqual(m["condition_structured_recall_extractable"], 0.0)
        self.assertIsNone(m["scope_accuracy"])


if __name__ == "__main__":
    unittest.main()
