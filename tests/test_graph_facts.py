"""공고 질의 그래프 근거(agent/rag/graph_facts.py, notice_qa graph_facts 노드, 2026-12-14): 외부 호출 없음."""
from __future__ import annotations

import asyncio
import hashlib
import json
import unittest
from unittest.mock import patch

from agent.agents.notice_qa import build_notice_qa
from agent.llm import LLMError
from agent.rag import graph_facts as F
from agent.rag.hybrid import HybridRetriever
from tests.test_search_eligibility import engine, metadata

ROWS = [
    {"notice_id": "N1", "cond_id": "N1#C-business_age", "attribute": "business_age", "operator": "LT",
     "value": '{"value": 3, "unit": "YEAR"}', "negate": None, "strength": "hard", "evidence_source": "API", "reviewed": False,
     "concepts": [], "basis": []},
    {"notice_id": "N1", "cond_id": "N1#C-region", "attribute": "region", "operator": "WITHIN",
     "value": '{"concept_id": "REGION:2700000000"}', "negate": None, "strength": "soft", "evidence_source": "API", "reviewed": False,
     "concepts": ["대구광역시"], "basis": []},
    {"notice_id": "N1", "cond_id": "GOLD:X", "attribute": "business_type", "operator": "IN", "value": '{"labels": ["중소기업"]}',
     "negate": False, "strength": "hard", "evidence_source": "NOTICE_TEXT", "reviewed": True, "concepts": ["중소기업"],
     "basis": [{"term": "중소기업", "law_name": "중소기업기본법", "article_no": "2", "law_url": "https://law"}]},
]


class DescribeTests(unittest.TestCase):
    def row(self, attr, value, op=None, **kw):
        return {"attribute": attr, "operator": op, "value": json.dumps(value, ensure_ascii=False), **kw}

    def test_age_ranges_merge(self):
        full = [{"min": 0, "max": 20}, {"min": 20, "max": 40}, {"min": 40, "max": None}]
        self.assertEqual(F.describe(self.row("founder_age", {"ranges": full})), "제한 없음")
        self.assertEqual(F.describe(self.row("founder_age", {"ranges": full[1:]})), "만 20세 이상")
        self.assertEqual(F.describe(self.row("founder_age", {"ranges": [full[1]]})), "만 20세 이상 40세 미만")
        self.assertEqual(F.describe(self.row("founder_age", {"ranges": [full[0]]})), "만 20세 미만")

    def test_business_age(self):
        self.assertEqual(F.describe(self.row("business_age", {"all_options": True}, "ANY")), "제한 없음")
        self.assertEqual(F.describe(self.row("business_age", {"value": 7, "unit": "YEAR"}, "LT")), "7년 미만")
        self.assertEqual(F.describe(self.row("business_age", {"value": 1.0, "unit": "YEAR"}, "GTE")), "1년 이상")

    def test_region_labels_and_negate(self):
        self.assertEqual(F.describe(self.row("region", {"concept_id": "REGION:NATIONWIDE"}, concepts=["전국"])), "전국")
        self.assertEqual(F.describe(self.row("region", {"labels": ["시흥시"]}, concepts=[])), "시흥시")
        self.assertEqual(F.describe(self.row("industry", "제조업", negate=True)), "제외: 제조업")
        self.assertIsNone(F.describe(self.row("applicant_type", {"labels": []}, concepts=[])))

    def test_fact_chunks_ids_text_and_order(self):
        cs = F.fact_chunks(ROWS, ["N1"])
        self.assertEqual([c["chunk_id"] for c in cs], ["N1#graph:business_type", "N1#graph:region", "N1#graph:business_age"])
        by = {c["chunk_id"]: c["text"] for c in cs}
        self.assertEqual(by["N1#graph:business_age"], "업력: 3년 미만 (공고 API 정형 필드, 검수 전)")
        self.assertEqual(by["N1#graph:region"], "지역: 대구광역시 (공고 API 정형 필드, 검수 전, 참고)")
        self.assertIn("정의 근거: 중소기업: 「중소기업기본법」 제2조", by["N1#graph:business_type"])

    def test_uninformative_api_values_are_dropped(self):
        api = {"evidence_source": "API", "reviewed": False, "notice_id": "N1", "concepts": [], "basis": []}
        broad = {**api, "attribute": "applicant_type", "operator": "IN",
                 "value": '{"labels": ["대학생", "일반인", "일반기업", "1인 창조기업"]}'}
        pre = {**api, "attribute": "applicant_type", "operator": "IN", "value": '{"labels": ["예비창업자"]}'}
        anyone_age = {**api, "attribute": "business_age", "operator": "ANY", "value": '{"all_options": true}'}
        nation = {**api, "attribute": "region", "operator": "WITHIN", "value": '{"concept_id": "REGION:NATIONWIDE"}', "concepts": ["전국"]}
        self.assertEqual([F.informative(r) for r in (broad, pre, anyone_age, nation)], [False, True, False, False])
        narrow_generic = {**broad, "value": '{"labels": ["일반기업", "1인 창조기업"]}'}
        mixed = {**broad, "value": '{"labels": ["일반기업", "예비창업자"]}'}
        self.assertFalse(F.informative(narrow_generic))  # API 일반 분류만 = 근거로 쓰지 않음
        self.assertTrue(F.informative(mixed))
        reviewed = {**broad, "reviewed": True}
        text = {**nation, "evidence_source": "NOTICE_TEXT"}
        self.assertTrue(F.informative(reviewed) and F.informative(text))
        cs = F.fact_chunks([broad, pre, anyone_age, nation], ["N1"])
        self.assertEqual([c["text"] for c in cs], ["신청 대상: 예비창업자 (공고 API 정형 필드, 검수 전)"])

    def test_intents_to_attrs_and_flag(self):
        self.assertEqual(F.wanted_attrs(["documents"]), [])
        self.assertEqual(F.wanted_attrs(["age"])[0], "founder_age")  # 질문한 조건이 앞
        self.assertEqual(sorted(F.wanted_attrs(["age"])), sorted(F.ATTRS))  # 나머지 조건도 모두
        self.assertEqual(F.wanted_attrs(["business_age", "region"])[:3], ["business_age", "applicant_type", "region"])
        self.assertIn("그 밖에", F.OTHER_CONDITIONS_RULE)
        self.assertNotIn("그 밖에", F.GRAPH_RULE)
        with patch.dict("os.environ", {"NOTICE_QA_GRAPH": "1"}):
            self.assertTrue(F.enabled())
        with patch.dict("os.environ", {"NOTICE_QA_GRAPH": ""}):
            self.assertFalse(F.enabled())
        self.assertTrue(F.enabled(True))


class Repo:
    def __init__(self, rows=ROWS, error=None):
        self.rows, self.error, self.calls = rows, error, []

    def notice_facts(self, ids, attrs):
        self.calls.append((list(ids), list(attrs)))
        if self.error:
            raise self.error
        return [r for r in self.rows if r["attribute"] in attrs]


class Stream:
    degraded, usage, provider, fallback_depth = False, None, "mock", 0

    def __init__(self, text):
        self.text = text

    async def tokens(self):
        yield self.text


class Router:
    def __init__(self, text):
        self.text, self.messages = text, None

    async def open_stream(self, role, messages):
        self.messages = messages
        return Stream(self.text)

    async def generate(self, role, messages, **kw):  # 질의 재작성 모델 없음 → 규칙 재작성
        raise LLMError("no rewrite model")


def doc(i, text, section="eligibility_api"):
    return {"chunk_id": f"N1#{section}:{i}", "notice_id": "N1", "source_system": "BIZINFO", "source": "BIZINFO",
            "section": section, "origin": "API", "text": text, "content_hash": hashlib.sha256(text.encode()).hexdigest()}


class NoticeQaGraphTests(unittest.TestCase):
    def run_qa(self, question, *, repo, router, crag="v1", graph_context=True):
        docs = [doc(0, "신청 자격 대구 소재 창업 3년 미만 기업 업력 대상"),
                doc(0, "제출 서류 사업계획서 신청서 제출 서류 목록", section="apply_method")]
        view = engine(docs).with_search_eligibility([metadata(c) for c in docs])
        events = []
        app = build_notice_qa(HybridRetriever(view.chunks, view.bm25), router, lambda _: {"title": "공고"}, lambda: {"N1"},
                              crag=crag, reranker=None, expand=False, graph=repo, graph_context=graph_context)

        async def go():
            state = None
            async for mode, data in app.astream({"question": question, "notice_ids": ["N1"], "rewrites": 0, "tools_used": [],
                                                 "failures": {}}, stream_mode=["custom", "values"]):
                if mode == "custom":
                    events.append(data)
                else:
                    state = data
            return state

        return asyncio.run(go()), events

    def test_eligibility_question_adds_graph_sources_and_accepts_citation(self):
        repo = Repo()
        router = Router("네, 업력 3년 미만 기업이 대상입니다. [N1#graph:business_age] ")
        s, events = self.run_qa("창업한 지 2년 됐는데 업력 조건 돼?", repo=repo, router=router)
        self.assertEqual(repo.calls[0][0], ["N1"])
        sources = json.loads(router.messages[1]["content"].split("<sources>")[1].split("</sources>")[0])
        self.assertIn("N1#graph:business_age", [x["id"] for x in sources])
        self.assertIn(F.SECTION_KO, [x["구역"] for x in sources])
        self.assertIn("원문을 따르고", router.messages[0]["content"])
        self.assertIn("그 밖에", router.messages[0]["content"])  # 자격 질문: 다른 조건 덧붙임 규칙
        self.assertIn("N1#graph:business_age", s["cited"])
        self.assertIn("graph_facts", s["tools_used"])
        graph_ev = [e for e in events if e.get("type", e.get("kind")) == "retrieval" and e.get("mode") == "graph"] or \
                   [e for e in events if e.get("mode") == "graph"]
        self.assertTrue(graph_ev)

    def test_content_question_skips_graph(self):
        repo = Repo()
        router = Router("사업계획서를 냅니다. [N1#apply_method:0] ")
        _, _ = self.run_qa("제출 서류 알려줘", repo=repo, router=router)
        self.assertIsNotNone(router.messages)
        self.assertEqual(repo.calls, [])
        self.assertNotIn("원문을 따르고", router.messages[0]["content"])
        self.assertNotIn("그 밖에", router.messages[0]["content"])

    def test_graph_failure_answers_without_graph(self):
        router = Router("대상은 원문 기준입니다. [N1#eligibility_api:0] ")
        s, _ = self.run_qa("업력 몇 년까지 신청 대상이야?", repo=Repo(error=OSError("down")), router=router)
        self.assertEqual(s["failures"].get("graph_facts"), "OSError")
        self.assertEqual(s["outcome"], "answered")
        # 그래프 근거가 없어도 자격 질문이면 덧붙임 규칙은 들어간다(원문만으로 답할 때)
        self.assertNotIn("원문을 따르고", router.messages[0]["content"])
        self.assertIn("그 밖에", router.messages[0]["content"])

    def test_off_by_default_does_not_call_repo(self):
        repo = Repo()
        with patch.dict("os.environ", {"NOTICE_QA_GRAPH": ""}):
            router = Router("원문 기준입니다. [N1#eligibility_api:0] ")
            self.run_qa("업력 몇 년까지 신청 대상이야?", repo=repo, router=router, graph_context=None)
        self.assertEqual(repo.calls, [])
        self.assertNotIn("그 밖에", router.messages[0]["content"])  # 꺼져 있으면 프롬프트도 예전 그대로

    def test_v2_path_also_adds_graph(self):
        repo = Repo()

        class R2(Router):
            async def complete(self, role, messages, **kw):  # v2 grade 모델이 없으면 규칙 grade로 내려간다
                raise RuntimeError("no grader")

        router = R2("업력 3년 미만입니다. [N1#graph:business_age] ")
        s, _ = self.run_qa("업력 몇 년까지 신청 대상이야?", repo=repo, router=router, crag="v2")
        self.assertTrue(repo.calls)
        self.assertIn("N1#graph:business_age", s["cited"])


if __name__ == "__main__":
    unittest.main()
