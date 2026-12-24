"""응답 속도와 '맞는 공고 없음' 오작동(2026-12-24)."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent.guard_check import ordered_check
from tools.graphrag.no_match import bm25_signals, core_query
from tools.graphrag.search import BM25

OK = SimpleNamespace(block=False)


def collect(sentences, checker=None, guard=lambda t: None, stats=None):
    async def run():
        return [x async for x in ordered_check(sentences, guard, checker, {} if stats is None else stats)]
    return asyncio.run(run())


class TestOrderedCheck(unittest.TestCase):
    def test_checked_sentence_does_not_wait_for_next_one(self):
        async def run():
            second = asyncio.Event()

            async def sentences():
                yield "첫 문장."
                await second.wait()  # 둘째 문장은 첫 문장을 받은 뒤에야 써진다
                yield "둘째 문장."

            async def checker(sent):
                return OK

            got = []
            async for sent, why in ordered_check(sentences(), lambda t: None, checker, {}):
                got.append(sent)
                second.set()
            return got

        self.assertEqual(asyncio.run(asyncio.wait_for(run(), 5)), ["첫 문장.", "둘째 문장."])

    def test_order_is_kept_when_later_check_finishes_first(self):
        async def sentences():
            for s in ("느림", "빠름"):
                yield s

        async def checker(sent):
            await asyncio.sleep(0.05 if sent == "느림" else 0)
            return OK

        self.assertEqual([s for s, _ in collect(sentences(), checker)], ["느림", "빠름"])

    def test_blocked_sentence_stops_everything_after_it(self):
        async def sentences():
            for s in ("좋음", "나쁨", "뒤"):
                yield s

        async def checker(sent):
            return SimpleNamespace(block=sent == "나쁨")

        stats = {}
        self.assertEqual(collect(sentences(), checker, stats=stats), [("좋음", None), (None, "model_promise")])
        self.assertEqual(stats, {"blocked": 1})

    def test_regex_violation_after_earlier_sentences(self):
        async def sentences():
            for s in ("좋음", "위반", "뒤"):
                yield s

        self.assertEqual(collect(sentences(), guard=lambda t: "forbidden" if t == "위반" else None),
                         [("좋음", None), (None, "forbidden")])

    def test_stream_error_is_raised_after_received_sentences(self):
        async def sentences():
            yield "받은 문장"
            raise ValueError("끊김")

        async def checker(sent):
            return None  # 점검 장애

        got, stats = [], {}

        async def run():
            async for item in ordered_check(sentences(), lambda t: None, checker, stats):
                got.append(item)

        with self.assertRaises(ValueError):
            asyncio.run(run())
        self.assertEqual((got, stats), ([("받은 문장", None)], {"failed": 1}))

    def test_closing_early_closes_the_source(self):
        closed = []

        async def sentences():
            try:
                while True:
                    yield "문장"
                    await asyncio.sleep(0)
            finally:
                closed.append(True)

        async def run():
            stream = ordered_check(sentences(), lambda t: None, None, {})
            await anext(stream)
            await stream.aclose()

        asyncio.run(run())
        self.assertEqual(closed, [True])


class TestNoTopicQuestion(unittest.TestCase):
    def test_question_about_my_conditions_has_no_topic(self):
        for q in ("내 조건으로 신청할 수 있는 지원사업 찾아줘", "내 조건으로 신청 가능한 공고 찾아주고 지원 금액도 알려줘",
                  "내 조건으로 신청 가능한 사업을 찾고 지원금과 마감일도 알려줘", "우리 회사 조건에 맞는 공고 있어?"):
            self.assertEqual(core_query(q), "", q)

    def test_topic_is_kept(self):
        self.assertIn("수출", core_query("내 조건에 맞는 수출 지원사업 찾아줘"))
        self.assertEqual(core_query("개인 이사 비용 지원"), "개인 이사 비용 지원")

    def test_only_off_topic_question_is_blocked(self):
        check = bm25_signals(BM25([{"notice_id": "N:1", "text": "스마트공장 구축 비용을 지원합니다"}]))
        self.assertFalse(check("내 조건으로 신청할 수 있는 지원사업 찾아줘")["no_match"])
        self.assertTrue(check("고양이 분양 상담 알려줘")["no_match"])


class TestJudgeWork(unittest.TestCase):
    def service(self):
        from datetime import date

        from api.services.eligibility import EngineEligibilityService
        from tools.graphrag.engine import Engine
        from tools.graphrag.regions import RegionGraph

        notices = [{"notice_id": "N:1", "title": "스마트공장 구축", "source": "BIZINFO", "is_open": True, "apply_status_kind": "ALWAYS",
                    "deadline": None, "conditions": [], "region_concept_ids": []}]
        engine = Engine.__new__(Engine)
        engine._live, engine._as_of = False, date(2026, 12, 24)
        engine.rg, engine.notices, engine.input_layer, engine.duplicate_of = RegionGraph(), notices, "test", {}
        engine.chunks = [{"notice_id": "N:1", "chunk_id": "N:1#a:0", "section": "a", "text": "스마트공장 구축 비용을 지원합니다"}]
        engine.by_id = {n["notice_id"]: n for n in notices}
        engine.bm25 = BM25(engine.chunks)
        service = EngineEligibilityService.__new__(EngineEligibilityService)
        service._engine, service.retriever, service._chunks_by = engine, None, None
        return service

    def test_chatbot_does_not_compute_relax_hints(self):
        from api.services.eligibility import EngineEligibilityService, judge_for_agent

        service = self.service()
        with patch.object(EngineEligibilityService, "relax_hints") as hints:
            out = judge_for_agent(service)({"founder_age": 30}, "고양이 분양 상담")
        self.assertEqual(out["reason_codes"], ["NO_MATCH", "NO_TOPIC_MATCH"])
        hints.assert_not_called()

    def test_find_page_still_gets_hints_and_reuses_the_same_evaluation(self):
        from api.schemas.eligibility import EligibilityRequest

        service = self.service()
        with patch.object(service._engine, "evaluate_all", wraps=service._engine.evaluate_all) as ev:
            out = service.judge(EligibilityRequest(profile={"founder_age": 30}, question="고양이 분양 상담"))
        self.assertIn("question", [h["field"] for h in out.relax_hints])
        seen = [(repr(c.args[0]), c.args[1]) for c in ev.call_args_list]
        self.assertEqual(len(seen), len(set(seen)))


class TestBm25(unittest.TestCase):
    def test_index_matches_plain_count(self):
        from tools.graphrag.search import tokenize

        texts = ["수출 바우처 AI 지원 AI", "", "가 나 수출"]
        b = BM25([{"notice_id": str(i), "text": t} for i, t in enumerate(texts)])
        self.assertEqual(b.len, [len(tokenize(t)) for t in texts])
        for i, t in enumerate(texts):
            for tok in set(tokenize(t)):
                self.assertIn((i, tokenize(t).count(tok)), b.index[tok])


if __name__ == "__main__":
    unittest.main()
