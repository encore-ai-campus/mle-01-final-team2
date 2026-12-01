"""공고 질의의 질문 의도별 추출형 답(모델 없음)·메타 답(마감·기관·링크) 시험. 네트워크·모델·데이터 없이 돈다.

2026-12-01 운영에서 본 문제를 재현한다.
- "나이 제한이 있나요? 제출 서류는 뭐예요?": 자격 청크(만 18세 이상~만 50세 미만)가 검색됐는데 추출형 답이 방법·제외 청크만 보여 줌
- "그 공고 마감은 언제야?": 마감일(메타)이 아니라 "지원 내용은 변동 가능" 청크로 답함

실행: python -m unittest tests.test_notice_qa_intent -v
"""
import asyncio
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("openai", "langgraph", "yaml", "numpy"))

NID = "BIZINFO:PBLN_000000000128120"
CHUNKS = [
    {"chunk_id": f"{NID}#title_summary:0", "notice_id": NID, "source": "BIZINFO", "section": "title_summary",
     "text": "[경남] 거제시 2027년 청년 창업농 맞춤형 지원사업 대상자 모집 공고\n청년 창업농 맞춤형 지원사업 대상자를 모집합니다."},
    {"chunk_id": f"{NID}#att_method@f0-184:0", "notice_id": NID, "source": "BIZINFO", "section": "att_method@f0-184",
     "text": "□ 신청방법: 본인 방문접수\n- 접수처: 거제시농업기술센터 농업정책과\n- 주소: 거제시 거제면 거제남서로 3567"},
    {"chunk_id": f"{NID}#att_exclusion@f0-1015:0", "notice_id": NID, "source": "BIZINFO", "section": "att_exclusion@f0-1015",
     "text": "□ 지원제외 대상\n- 지방자치단체 보조금 관리에 관한 법률 제32조에 해당하는 자"},
    {"chunk_id": f"{NID}#eligibility_api:0", "notice_id": NID, "source": "BIZINFO", "section": "eligibility_api",
     "text": "관내 거주 청년농업인: 만 18세 이상 ~ 만 50세 미만(77~09년생)\n- 농업법인: 영농조합법인, 농업회사법인"},
    {"chunk_id": f"{NID}#att_benefit@f0-531:0", "notice_id": NID, "source": "BIZINFO", "section": "att_benefit@f0-531",
     "text": "□ 지원내용: 개소당 6천만원 이내 지원. 지원 내용은 사업 여건에 따라 변동 가능"},
    {"chunk_id": f"{NID}#att_method@f0-900:0", "notice_id": NID, "source": "BIZINFO", "section": "att_method@f0-900",
     "text": "□ 제출서류: 사업신청서 1부, 주민등록등본 1부, 개인정보 수집·이용 동의서 1부"},
    {"chunk_id": "N2#title_summary:0", "notice_id": "N2", "source": "KSTARTUP", "section": "title_summary", "text": "소상공인 지원 공고"},
    {"chunk_id": "N2#eligibility_api:0", "notice_id": "N2", "source": "KSTARTUP", "section": "eligibility_api",
     "text": "부산 소재 소상공인. 업력 3년 이내"},
]
META = {NID: {"title": "거제시 청년 창업농 맞춤형 지원", "source": "BIZINFO", "detail_url": "https://example.org/128120",
              "fetched_at": "2026-11-30", "deadline": "2099-12-22", "start": "2099-11-24", "apply_status_kind": "DATE_RANGE",
              "org": "경상남도 거제시"},
        "N2": {"title": "소상공인 지원", "source": "KSTARTUP", "detail_url": "https://example.org/2", "fetched_at": "2026-11-24",
               "deadline": None, "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED", "org": "부산시"}}


class TiedRetriever:
    """운영처럼 한 공고 안에서 RRF 점수가 거의 같고, 순서는 방법·제외·…·자격(4위) 순으로 돌려준다."""

    ORDER = [1, 2, 4, 3, 0]

    def __init__(self):
        self.chunks = CHUNKS
        self.queries = []

    def search_detailed(self, query, allowed, top):
        self.queries.append(query)
        cs = [CHUNKS[i] for i in self.ORDER]
        cs = [c for c in cs if allowed is None or c["notice_id"] in allowed]
        return {"mode": "hybrid", "hits": [{"chunk": c, "score": 0.016 - i * 1e-4, "dense": 0.45} for i, c in enumerate(cs[:top])]}


class DownRouter:
    """모델이 모두 내려간 상태(운영 SERVICE_DEGRADED)."""

    async def generate(self, role, messages, schema=None):
        from agent.llm import AllProvidersFailed

        raise AllProvidersFailed(role)

    async def open_stream(self, role, messages):
        from agent.llm import AllProvidersFailed

        raise AllProvidersFailed(role)


def run(qa, question, notice_ids=None, **extra):
    from agent.agents.notice_qa import run_qa

    async def go():
        return [e async for e in run_qa(qa, {"question": question, "notice_ids": notice_ids, **extra})]

    return asyncio.run(go())


def text_of(ev):
    return "".join(e["text"] for e in ev if e["type"] == "token")


class TestIntentRules(unittest.TestCase):
    def test_detect_intents_in_question_order(self):
        from agent.agents.notice_qa import detect_intents, is_meta_question, meta_kinds

        self.assertEqual(detect_intents("나이 제한이 있나요? 제출 서류는 뭐예요?"), ["age", "documents"])
        self.assertEqual(detect_intents("서류랑 지원 금액 알려줘"), ["documents", "benefit"])
        self.assertEqual(detect_intents("나이 조건이 어떻게 돼?"), ["age"])  # 구체적인 자격 의도가 있으면 넓은 '대상'은 뺀다
        self.assertEqual(detect_intents("신청 대상이 누구야?"), ["target"])
        self.assertEqual(detect_intents("어디서 신청해?"), ["apply_method"])
        self.assertEqual(meta_kinds("그 공고 마감은 언제야?"), ["deadline"])
        self.assertEqual(meta_kinds("결과 발표는 언제야?"), [])  # 신청 기간이 아닌 일정은 메타로 답하지 않는다
        self.assertTrue(is_meta_question("마감이 언제까지야?"))
        self.assertTrue(is_meta_question("주관 기관이 어디야?"))
        self.assertFalse(is_meta_question("마감이랑 제출 서류 알려줘"))  # 메타 밖 의도가 섞임
        self.assertFalse(is_meta_question("제출 서류는?"))

    def test_pick_prefers_section_and_keyword(self):
        from agent.agents.notice_qa import pick_for_intent

        order = [CHUNKS[i] for i in TiedRetriever.ORDER]
        self.assertEqual(pick_for_intent("age", order)[0]["chunk_id"], f"{NID}#eligibility_api:0")
        self.assertEqual(pick_for_intent("documents", order + [CHUNKS[5]])[0]["chunk_id"], f"{NID}#att_method@f0-900:0")
        self.assertIsNone(pick_for_intent("evaluation", order))

    def test_meta_sentences(self):
        from agent.agents.notice_qa import meta_sentences

        m = META[NID]
        self.assertEqual(meta_sentences(m, ["deadline"], today="2099-01-01"), ["신청 기간은 2099-11-24 ~ 2099-12-22입니다."])
        self.assertIn("마감일이 지났습니다", meta_sentences({"deadline": "2026-01-01"}, ["deadline"], today="2026-12-01")[0])
        self.assertIn("예산 소진 시까지", meta_sentences(META["N2"], ["deadline"])[0])
        self.assertIsNone(meta_sentences({"apply_status_kind": "DATE_RANGE"}, ["deadline"]))  # 날짜가 없으면 원문 검색으로
        self.assertEqual(meta_sentences(m, ["org"]), ["주관 기관은 경상남도 거제시입니다."])
        self.assertIsNone(meta_sentences(m, ["contact"]))  # 메타에 문의처가 없으면 원문에서 찾는다
        self.assertIn("010-0000-0000", meta_sentences({"contact_phone_raw": "010-0000-0000"}, ["contact"])[0])

    def test_assumed_note(self):
        from agent.agents.notice_qa import assumed_note

        self.assertEqual(assumed_note({"how": "first", "position": 1, "candidates": 3}, "가"),
                         "첫 번째 공고「가」 기준으로 답합니다. 다른 공고라면 카드의 '이 공고에 질문'을 눌러 주세요.")
        self.assertEqual(assumed_note({"how": "ordinal", "position": 2, "candidates": 3}, "나"), "두 번째 공고「나」 기준으로 답합니다.")
        self.assertIsNone(assumed_note({"how": "single"}, "가"))
        self.assertIsNone(assumed_note(None, "가"))


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestNoticeQaIntentGraph(unittest.TestCase):
    def build(self, router=None, crag="v1"):
        from agent.agents import build_notice_qa

        self.r = TiedRetriever()
        return build_notice_qa(self.r, router, META.get, lambda: {NID, "N2"}, crag=crag, expand=False, reranker=None)

    def test_degraded_multi_intent_answers_each(self):
        for router, crag in ((None, "v1"), (DownRouter(), "v1"), (DownRouter(), "v2")):
            ev = run(self.build(router, crag), "나이 제한이 있나요? 제출 서류는 뭐예요?", [NID])
            done = ev[-1]
            self.assertEqual(done["reason_code"], "SERVICE_DEGRADED", crag)
            text = text_of(ev)
            self.assertIn("· 나이(연령):", text)
            self.assertIn("만 18세 이상 ~ 만 50세 미만", text)
            self.assertIn(f"[{NID}#eligibility_api:0]", text)
            self.assertIn("· 제출 서류:", text)
            self.assertIn("주민등록등본", text)  # 검색 결과 밖(같은 공고의 다른 청크)에서 보충
            self.assertLess(text.index("나이(연령)"), text.index("제출 서류"))  # 질문 순서대로
            self.assertEqual(done["cited"], [f"{NID}#eligibility_api:0", f"{NID}#att_method@f0-900:0"])
            # 검색 결과에 없던 청크는 화면이 인용을 보이도록 retrieval 이벤트로 낸다
            extra = [e for e in ev if e["type"] == "retrieval" and e["mode"] == "intent"]
            self.assertEqual([c["chunk_id"] for c in extra[0]["chunks"]], [f"{NID}#att_method@f0-900:0"])
            shown = {c["chunk_id"] for e in ev if e["type"] == "retrieval" for c in e["chunks"]}
            self.assertTrue(set(done["cited"]) <= shown)

    def test_degraded_without_intent_keeps_old_top3(self):
        ev = run(self.build(), "이 사업 좀 알려줘", [NID])
        self.assertEqual(ev[-1]["cited"], [c["chunk_id"] for c in [CHUNKS[i] for i in TiedRetriever.ORDER][:3]])

    def test_deadline_from_metadata_with_and_without_model(self):
        for router in (None, DownRouter()):
            ev = run(self.build(router), "그 공고 마감은 언제야?", [NID])
            text, done = text_of(ev), ev[-1]
            self.assertIn("공고 원문 기준으로", text)
            self.assertIn("2099-11-24 ~ 2099-12-22", text)
            self.assertNotIn("변동 가능", text)
            self.assertEqual(done["outcome"], "answered")
            self.assertEqual(done["cited"], [f"{NID}#title_summary:0"])
            self.assertIn("answer_metadata", done["tools_used"])
            self.assertNotIn("retrieve", done["tools_used"])  # 원문 검색을 하지 않는다
            ret = [e for e in ev if e["type"] == "retrieval"]
            self.assertEqual((ret[0]["mode"], [c["chunk_id"] for c in ret[0]["chunks"]]), ("metadata", [f"{NID}#title_summary:0"]))
            cit = next(e for e in ev if e["type"] == "citation")
            self.assertEqual(cit["chunk_ids"], [f"{NID}#title_summary:0"])
        self.assertEqual(self.r.queries, [])

    def test_meta_needs_scope_and_falls_back(self):
        ev = run(self.build(), "마감 언제야?")  # 공고를 정하지 않으면 메타로 답하지 않는다(원문 검색)
        self.assertIn("retrieve", ev[-1]["tools_used"])
        # 여러 공고면 공고마다 한 줄, 날짜 없는 공고는 모집 방식으로 답한다
        ev = run(self.build(), "마감 언제야?", [NID, "N2"])
        text = text_of(ev)
        self.assertIn("「거제시 청년 창업농 맞춤형 지원」의 신청 기간은", text)
        self.assertIn("「소상공인 지원」의 신청 기한은", text)
        self.assertEqual(ev[-1]["cited"], [f"{NID}#title_summary:0", "N2#title_summary:0"])

    def test_degraded_mixed_meta_and_content(self):
        ev = run(self.build(DownRouter()), "마감이랑 제출 서류 알려줘", [NID])
        text = text_of(ev)
        self.assertIn("2099-12-22", text)
        self.assertIn("주민등록등본", text)
        self.assertEqual(ev[-1]["cited"], [f"{NID}#title_summary:0", f"{NID}#att_method@f0-900:0"])

    def test_assumed_note_is_emitted_once(self):
        ev = run(self.build(), "마감 언제야?", [NID], assumed={"how": "first", "position": 1, "candidates": 3})
        text = text_of(ev)
        self.assertTrue(text.startswith("첫 번째 공고「거제시 청년 창업농 맞춤형 지원」 기준으로 답합니다."))
        self.assertEqual(text.count("기준으로 답합니다"), 1)
        ev = run(self.build(), "제출 서류는?", [NID], assumed={"how": "ordinal", "position": 2, "candidates": 3})
        self.assertEqual(text_of(ev).count("두 번째 공고"), 1)


if __name__ == "__main__":
    unittest.main()
