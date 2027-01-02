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

    async def test_general_drops_uncited_claim_and_repeated_name(self):
        """운영 9B 답(2026-12-29): 근거 없는 "네, …할 수 있습니다"가 먼저 나가고, 「」 없이 쓴 공고 이름이 두 번 나왔다."""
        from tests.test_orchestration import META

        title = META["N1"]["title"]
        ev, _cid = await self.events(f"네, 사업화 자금을 제출합니다. {title}에서는 지원 내용은 사업화 자금입니다 [{{ID}}]. 자세한 내용은 공고 원문에서 확인해 주세요.",
                                     general=True, notice_ids=None)
        text = self.text(ev)
        self.assertNotIn("제출합니다", text)
        self.assertIn("지원 내용은 사업화 자금입니다", text)
        self.assertNotIn("기준:", text)
        self.assertIn("공고 원문에서 확인해 주세요", text)

    async def test_general_without_evidence_is_not_empty(self):
        """근거 있는 문장이 하나도 없으면 빈 답이 아니라 못 찾았다는 안내를 낸다."""
        ev, _cid = await self.events("네, 할 수 있습니다.", general=True, notice_ids=None)
        self.assertIn("확인되지 않았습니다", self.text(ev))
        self.assertEqual(ev[-1]["outcome"], "held")

    def test_drop_titles(self):
        """공고 이름의 숫자만 대조에서 빠지고, 본문의 숫자는 남는다."""
        from agent.agents.notice_qa import drop_titles

        titles = ["[경북] 2026년 3차 가나 지원사업 공고"]
        for sent in ("「[경북] 2026년 3차 가나 지원사업 공고」는 50만원을 지원합니다.", "[경북] 2026 년 3 차 가나 지원사업 공고는 50만원을 지원합니다.",
                     "「2026년 3차 가나 지원사업」은 50만원을 지원합니다."):
            with self.subTest(sent):
                out = drop_titles(sent, titles)
                self.assertNotIn("2026", out)
                self.assertIn("50만원", out)
        self.assertIn("2027", drop_titles("「2027년 다른 공고」는 2027년에 시작합니다.", titles))

    def test_doc_quotes(self):
        from agent.agents.notice_qa import doc_quotes

        def chunk(i, n, text):
            return {"chunk_id": f"{n}#att_method:{i}", "notice_id": n, "section": "att_method", "text": text}

        chunks = [chunk(0, "A", "제출서류: 신청서"), chunk(1, "A", "통장 사본(대표자 본인 명의만 가능) 1부"), chunk(0, "B", "통장사본 1부"), chunk(0, "C", "온라인 접수")]
        got = [x for x, _ in doc_quotes("통장사본은 대표자 개인 명의도 괜찮나요?", chunks, lambda n: f"{n} 공고")]
        self.assertEqual(got, ["· 「A 공고」 원문: 통장 사본(대표자 본인 명의만 가능) 1부 [A#att_method:1]", "· 「B 공고」 원문: 통장사본 1부 [B#att_method:0]"])
        self.assertEqual(doc_quotes("영업신고 전에 뭘 챙겨요?", chunks, lambda n: n), [])

    def test_names_other_notice(self):
        """R-11: 이름은 산불피해 공고인데 근거는 구미 공고였다(2027-01-02 시험)."""
        from agent.agents.notice_qa import names_other_notice as other

        fire, gumi = "[경북] 2027년 산불피해기업 재해시설자금 이차보전 지원 계획 공고", "[경북] 2026년 구미 국가산업단지 스마트 안전솔루션 모집 공고"
        all_ = [fire, gumi]
        self.assertTrue(other("「[경북] 2027 년 산불피해기업 재해시설자금 이차보전 지원 계획 공고」는 이메일로 접수합니다 [A#x:0].", [gumi], all_))
        self.assertTrue(other(f"{fire}는 이메일로 접수합니다 [A#x:0].", [gumi], all_))
        for sent, cited in [(f"「{gumi}」는 이메일로 접수합니다 [A#x:0].", [gumi]),            # 이름과 근거가 같다
                            ("「구미 국가산업단지 스마트 안전솔루션」은 이메일로 접수합니다 [A#x:0].", [gumi]),  # 줄여 부름
                            (f"「{fire}」와 「{gumi}」는 이메일로 접수합니다 [A#x:0].", [gumi]),  # 근거 공고도 불렀다
                            ("「중소기업기본법」에 따른 중소기업이 대상입니다 [A#x:0].", [gumi]),     # 공고 이름이 아니다
                            ("이메일로 접수합니다 [A#x:0].", [gumi]), (f"「{fire}」를 확인해 주세요.", [])]:
            self.assertFalse(other(sent, cited, all_), sent)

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
