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
                  "내 조건으로 신청 가능한 사업을 찾고 지원금과 마감일도 알려줘", "우리 회사 조건에 맞는 공고 있어?", "업력 3년인 내 조건에 맞는 공고 찾아줘"):
            self.assertEqual(core_query(q), "", q)

    def test_follow_up_item_is_not_a_topic(self):
        """찾은 공고에 이어서 묻는 항목(신청 방법·서류·문의처)은 주제가 아니다."""
        for item in ("신청 방법도", "신청방법도", "제출 서류도", "필요한 서류도", "신청 절차도", "접수처도", "문의처도", "담당 기관도", "지원 내용도",
                     "지원 대상도", "어떻게 신청하는지도", "어디서 신청하는지도", "언제까지인지도", "지원금이 얼마인지도", "신청서 양식도", "접수 기간이랑 신청 방법도"):
            q = f"내 조건으로 신청 가능한 공고 찾아주고 {item} 알려줘"
            self.assertEqual(core_query(q), "", q)

    def test_topic_next_to_follow_up_item_is_kept(self):
        for q, topic in (("내 조건에 맞는 수출 지원사업 찾고 신청 방법도 알려줘", "수출"), ("고양이 분양 상담 방법 알려줘", "고양이"),
                         ("양식장 지원사업 찾아줘", "양식장"), ("내용증명 지원", "내용증명"), ("방법론 교육", "방법론")):
            self.assertIn(topic, core_query(q), q)

    def test_request_sentence_keeps_only_the_topic(self):
        """부탁하는 문장은 주제 낱말로만 덮음을 잰다. 낱말만 적은 질의는 그대로 둔다."""
        self.assertEqual(core_query("내 조건에 맞는 수출 지원사업 찾고 신청 방법도 알려줘"), "수출")
        self.assertEqual(core_query("마케팅 지원사업 찾아주고 제출 서류도 알려줘"), "마케팅")
        self.assertEqual(core_query("스마트공장 구축 신청 방법"), "스마트공장 구축 신청 방법")
        check = bm25_signals(BM25([{"notice_id": "N:1", "text": "수출 물류비를 지원합니다"}]))
        self.assertFalse(check("내 조건에 맞는 수출 지원사업 찾고 신청 방법도 알려줘")["no_match"])

    def test_topic_is_kept(self):
        self.assertIn("수출", core_query("내 조건에 맞는 수출 지원사업 찾아줘"))
        self.assertEqual(core_query("개인 이사 비용 지원"), "개인 이사 비용 지원")

    def test_only_off_topic_question_is_blocked(self):
        check = bm25_signals(BM25([{"notice_id": "N:1", "text": "스마트공장 구축 비용을 지원합니다"}]))
        self.assertFalse(check("내 조건으로 신청할 수 있는 지원사업 찾아줘")["no_match"])
        self.assertFalse(check("내 조건으로 신청 가능한 공고 찾아주고 신청 방법도 알려줘")["no_match"])
        self.assertTrue(check("고양이 분양 상담 알려줘")["no_match"])
        self.assertTrue(check("고양이 분양 상담 찾고 신청 방법도 알려줘")["no_match"])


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


class TestPrecisionReading(unittest.TestCase):
    def test_ranked_precision_and_ceiling(self):
        from tools.eval_notice_qa import ranked_precision, score

        self.assertEqual(ranked_precision(["g", "x", "y"], ["g"]), 1.0)
        self.assertEqual(ranked_precision(["x", "g"], ["g"]), 0.5)
        self.assertEqual(ranked_precision(["x"], ["g"]), 0.0)
        row = {"kind": "answerable", "stratum": "A", "question": "얼마야?", "chunk_ids": ["g"], "context": ["g", "x", "y", "z"],
               "retrieved": ["g"], "cited": ["g"], "outcome": "answered", "provider": "vllm", "text": "답"}
        m = score([row])["answerable_metrics"]
        self.assertEqual((m["context_precision"], m["context_precision_max"], m["context_precision_ranked"], m["citation_precision"]),
                         (0.25, 0.25, 1.0, 1.0))


class TestRegionFacts(unittest.TestCase):
    def test_facts_give_the_same_answer_as_the_functions(self):
        from tools.graphrag.region_filter import is_maybe_other_region, is_other_region, region_facts, sido_of
        from tools.graphrag.regions import RegionGraph

        rg = RegionGraph()
        seoul, busan = "REGION:1100000000", "REGION:2600000000"
        notices = [{"notice_id": str(i), "title": t, "org": o, "conditions": c, "region_concept_ids": r} for i, (t, o, c, r) in enumerate([
            ("[부산] 창업 지원", "부산광역시", [], [busan]), ("[서울] 창업 지원", "서울특별시", [], [seoul]), ("전국 창업 지원", "중소벤처기업부", [], []),
            ("부산 해운대 전시회 참가", "협회", [{"cond_id": "c", "attribute": "region", "strength": "hard", "value": {"concept_id": busan}}], [])])]
        for n in notices:
            facts = region_facts(n, rg)
            for region in (seoul, busan):
                sidos = sido_of(region, rg)
                self.assertEqual(facts.is_other(sidos), is_other_region(n, sidos, rg), (n["title"], region))
                self.assertEqual(facts.is_maybe_other(sidos), is_maybe_other_region(n, sidos, rg), (n["title"], region))
        self.assertTrue(region_facts(notices[0], rg).is_other({seoul}))
        self.assertFalse(region_facts(notices[2], rg).is_other({seoul}))


if __name__ == "__main__":
    unittest.main()
