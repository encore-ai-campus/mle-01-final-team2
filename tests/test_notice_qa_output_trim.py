"""공고 질의 출력 가드: 금지 표현 문장만 빼고, 남는 근거가 없으면 원문 구역을 그대로 보인다(2026-12-08). 모델·네트워크 없이 돈다.

실행: python -m unittest tests.test_notice_qa_output_trim -v
"""
import json
import re
import unittest

SAFE = "자세한 내용은 아래 원문 구역과 공고 원문을 직접 확인해 주세요."


class QaOutputTrimTests(unittest.IsolatedAsyncioTestCase):
    async def events(self, answer: str, **request):
        """answer 안의 {ID}는 모델에 넘긴 첫 근거 id로 바꾼다. 3글자씩 잘라 흘려 문장 경계가 조각에 걸리게 한다."""
        from agent.agents import build_notice_qa
        from agent.agents.notice_qa import run_qa
        from tests.test_notice_qa_crag import FakeRouter
        from tests.test_orchestration import META, retriever

        class Stream:
            provider = "fake"
            degraded = False
            fallback_depth = 0
            usage = {}

            def __init__(self, text):
                self.text = text

            async def tokens(self):
                for pos in range(0, len(self.text), 3):
                    yield self.text[pos:pos + 3]

        class Router(FakeRouter):
            async def open_stream(self, role, messages):
                sources = json.loads(re.search(r"<sources>(.*)</sources>", messages[-1]["content"], re.S)[1])
                self.first_id = sources[0]["id"]
                return Stream(answer.replace("{ID}", sources[0]["id"]))

        router = Router(lambda question, sources: {c["id"]: "relevant" for c in sources})
        graph = build_notice_qa(retriever(), router, META.get, lambda: {"N1", "N2"}, crag="v2", expand=False)
        ev = [e async for e in run_qa(graph, {"question": "지원 내용은?", "notice_ids": ["N1"], **request})]
        return ev, router.first_id

    @staticmethod
    def text(ev):
        return "".join(e.get("text", "") for e in ev if e["type"] == "token")

    async def test_names_the_notice_when_none_was_chosen(self):
        """공고를 고르지 않은 질문: "네,"로 단정하지 않고 어느 공고 기준인지 밝힌다. 공고를 골랐으면 그대로 둔다."""
        answer = "네, 지원 내용은 사업화 자금입니다 [{ID}]. 자세한 내용은 공고 원문에서 확인해 주세요."
        ev, _cid = await self.events(answer, general=True, notice_ids=None)
        self.assertRegex(self.text(ev), r"^「[^」]+」 기준: 지원 내용은 사업화 자금입니다")
        ev, _cid = await self.events(answer)
        self.assertNotIn("기준:", self.text(ev))

    def test_name_notice(self):
        from agent.agents.notice_qa import name_notice

        a, b = "[경기] 가나 지원사업 공고", "다라 지원사업 공고"
        for sent, titles, want in (
                ("네, 대표자 명의만 가능합니다.", [a], f"「{a}」 기준: 대표자 명의만 가능합니다."),
                ("완납증명서를 냅니다.", [a, b], f"「{a}」 등 공고 2건 기준: 완납증명서를 냅니다."),
                ("아니요, 「가나 지원사업 공고」는 방문 접수만 받습니다.", [a], "「가나 지원사업 공고」는 방문 접수만 받습니다."),
                ("「중소기업기본법」에 따른 기업이어야 합니다.", [a], f"「{a}」 기준: 「중소기업기본법」에 따른 기업이어야 합니다."),
                ("공고마다 다릅니다.", [a, b], "공고마다 다릅니다."),
                ("자세한 내용은 공고 원문에서 확인해 주세요.", [], "자세한 내용은 공고 원문에서 확인해 주세요."),
                ("네.", [], "")):
            with self.subTest(sent):
                self.assertEqual(name_notice(sent, titles), want)

    async def test_drops_only_forbidden_sentence(self):
        ev, cid = await self.events("지원 내용은 사업화 자금입니다 [{ID}]. 멘토링도 받을 수 있습니다 [{ID}]. "
                                    "자세한 내용은 공고 원문에서 확인해 주세요.")
        text = self.text(ev)
        self.assertIn("지원 내용은 사업화 자금입니다", text)
        self.assertNotIn("받을 수 있습니다", text)
        self.assertIn("자세한 내용은 공고 원문에서 확인해 주세요.", text)
        self.assertNotIn(SAFE, text)
        self.assertNotIn("공고 원문을 그대로 옮깁니다", text)
        self.assertTrue(any(e.get("code") == "OUTPUT_BLOCKED" for e in ev if e["type"] == "banner"))
        self.assertEqual(ev[-1]["outcome"], "answered")

    async def test_quotes_source_when_only_cited_sentence_is_dropped(self):
        ev, cid = await self.events("인사·노무, 세무·회계 분야 상담을 받을 수 있습니다 [{ID}]. 자세한 내용은 공고 원문에서 확인해 주세요.")
        text = self.text(ev)
        self.assertNotIn("받을 수 있습니다", text)
        self.assertNotIn(SAFE, text)
        self.assertIn("공고 원문을 그대로 옮깁니다", text)
        self.assertIn(f"[{cid}]", text)
        # 원문 인용이 마무리 안내보다 먼저 나온다
        self.assertLess(text.index("공고 원문을 그대로 옮깁니다"), text.index("자세한 내용은 공고 원문에서 확인해 주세요."))
        self.assertEqual(ev[-1]["outcome"], "answered")
        cited = next(e for e in ev if e["type"] == "citation")["chunk_ids"]
        self.assertIn(cid, cited)

    async def test_falls_back_to_safe_text_when_nothing_to_quote(self):
        ev, _ = await self.events("지원을 받을 수 있습니다. 자세한 내용은 공고 원문에서 확인해 주세요.")
        text = self.text(ev)
        self.assertNotIn("받을 수 있습니다", text)
        self.assertIn(SAFE, text)
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    async def test_normal_answer_unchanged(self):
        ev, _ = await self.events("제출 서류는 사업계획서입니다 [{ID}]. 자세한 내용은 공고 원문에서 확인해 주세요.")
        text = self.text(ev)
        self.assertIn("제출 서류는 사업계획서입니다", text)
        self.assertIn("자세한 내용은 공고 원문에서 확인해 주세요.", text)
        self.assertFalse(any(e.get("code") == "OUTPUT_BLOCKED" for e in ev if e["type"] == "banner"))


if __name__ == "__main__":
    unittest.main()
