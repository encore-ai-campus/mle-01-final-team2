"""쉬운 용어 풀이집: 뜻만 묻는 질문은 모델 없이 답하고, 다른 질문의 길은 바꾸지 않는다."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("langgraph", "yaml", "pydantic"))


def names(entries):
    return [e["term"] for e in entries]


@unittest.skipUnless(HAS_DEPS, "langgraph·pyyaml·pydantic이 필요하다")
class TestPlainTerms(unittest.TestCase):
    def test_data(self):
        import yaml

        from agent.agents.plain_terms import PATH, load_plain_terms
        from agent.guards import garbled

        data = yaml.safe_load(PATH.read_text(encoding="utf-8"))
        terms = data["terms"] + data["law_terms"]
        seen = [n.replace(" ", "").lower() for e in terms for n in {e["term"].replace(" ", ""), *(a.replace(" ", "") for a in e.get("aliases", []))}]
        self.assertEqual(len(seen), len(set(seen)), "같은 말이 두 항목에 있다")
        self.assertEqual(set(seen), set(load_plain_terms()))
        for e in terms:
            self.assertTrue((e.get("source") or e.get("text_hash")) and e["text"].startswith(e["term"]), e["term"])
            self.assertFalse(garbled(e["text"]), e["term"])

    def test_asked(self):
        from agent.agents.plain_terms import asked

        for q, want in {
            "업력이 뭐야?": ["업력"], "업력 뜻": ["업력"], "업력이란?": ["업력"], "업력이라는 말이 무슨 뜻이에요?": ["업력"],
            "공고에 나오는 상시 근로자가 뭔가요?": ["상시근로자"], "그럼 바우처는 뭐예요": ["바우처"], "자기부담금이 뭔지 알려줘": ["자부담"],
            "이차보전 쉽게 설명해줘": ["이차보전"], "팁스가 무엇인가요?": ["TIPS"], "tips가 뭐야": ["TIPS"],
            "'현물'이 무슨 말이야?": ["현물"], "개인사업자랑 법인사업자 차이가 뭐야?": ["개인사업자", "법인사업자"],
            "운전자금과 시설자금은 뭐가 달라?": ["운전자금", "시설자금"],
            "중소기업이 뭐야?": ["중소기업"], "소상공인 기준이 뭐야?": ["소상공인"], "중소기업 범위 알려줘": ["중소기업"], "1인창조기업이란?": ["1인 창조기업"],
            "소상공인이랑 중소기업은 뭐가 달라?": ["소상공인", "중소기업"], "소공인과 소상공인 차이가 뭐야?": ["소공인", "소상공인"],
            "기술혁신형 중소기업이 뭐야?": ["이노비즈"],
        }.items():
            self.assertEqual(names(asked(q)), want, q)
        for q in ("바우처 신청 방법이 뭐야?", "바우처 알려줘", "융자 뭐 있어?", "자부담 얼마야?", "이 공고 업력 기준이 뭐야?", "업력 7년 이내 기업 공고 찾아줘",
                  "우리 회사 업력이 뭐야?", "수출바우처가 뭐야?", "보증금이 뭐야?", "우리 회사는 중소기업이야?", "소상공인 지원사업 기준이 뭐야?", "청년 공고 알려줘", "업력", "매출액 기준이 뭐야?", "법인사업자도 신청할 수 있어?", ""):
            self.assertEqual(asked(q), [], q)

    def test_find_keeps_word_boundary(self):
        from agent.agents.plain_terms import find

        self.assertEqual(names(find("업력이라는 단어가 어려운데 풀어서 말해줘")), ["업력"])
        self.assertEqual(find("보증금 뜻이 뭐야"), [])
        self.assertEqual(find("벤처기업 뜻이 뭐야"), [])

    def test_route(self):
        from agent.orchestrator import rule_plan

        def plan(q, notice=None, profile=None):
            return rule_plan(q, profile, notice, lambda t: "중소기업" in t)[0]

        self.assertEqual(plan("업력이 뭐야?"), ["definition"])
        self.assertEqual(plan("업력이 뭐야?", profile={"region": "11"}), ["definition"])
        self.assertEqual(plan("자부담이 뭐야?"), ["definition"])
        self.assertEqual(plan("자부담이 뭐야?", "N1"), ["definition", "notice_qa"])  # 공고를 보며 물으면 그 공고 내용도
        self.assertEqual(plan("자부담이 무슨 뜻이야?", "N1"), ["definition"])
        self.assertEqual(plan("바우처 신청 방법이 뭐야?"), ["notice_qa"])

    def ask(self, q, terms=None, cards=False, **req):
        import asyncio

        from agent.agents import build_definition, run_definition
        from agent.orchestrator import build_orchestrator, run_orchestrated

        calls = []

        async def qa(r):
            calls.append(r)
            yield {"type": "done", "outcome": "held", "reason_code": "NO_EVIDENCE"}

        dg = build_definition(None, lambda: terms or {})
        g = build_orchestrator({"definition": lambda r: run_definition(dg, r), "notice_qa": qa, "eligibility": qa}, None, answer_check=False)

        async def go():
            return [e async for e in run_orchestrated(g, {"question": q, **req})]

        ev = asyncio.run(go())
        out = "".join(e["text"] for e in ev if e["type"] == "token"), ev[-1], calls
        return (*out, [e["term"] for e in ev if e["type"] == "definition"]) if cards else out

    def test_answers_without_model(self):
        from agent.agents.plain_terms import FOOTER

        text, done, calls = self.ask("업력이 뭐야?")
        self.assertTrue(text.startswith("업력은 사업을 시작한 날부터"))
        self.assertIn(FOOTER, text)
        self.assertEqual((done["outcome"], done["reason_code"], done["provider"], calls), ("answered", None, None, []))

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / "data" / "ref" / "term_standard_v0.1.json").exists(), "법령 자료가 없다")
    def test_law_terms_match_statutes(self):
        """풀이가 있는 법령 용어는 사전의 용어와 같고, 지금 원문을 보고 쓴 것이다. 원문이 바뀌면 여기서 걸린다."""
        from agent.agents import load_terms
        from agent.agents.plain_terms import fresh, load_plain_terms

        laws = load_terms()
        plain = {e["term"]: e for e in load_plain_terms().values() if e.get("law")}
        self.assertEqual(set(plain), set(laws))
        self.assertEqual([t for t, e in plain.items() if not fresh([e], laws)], [])

    def law(self, term, text):
        return {term: {"term": term, "law": "시험법", "article": "제2조", "text": text, "law_url": None, "needs_review": False,
                       "review_status": "확인", "delegated_basis": [], "concept": None}}

    def test_law_answer_and_stale_text(self):
        """법령 용어는 원문 카드와 풀이를 함께 보인다. 원문이 바뀌었으면 풀이를 쓰지 않는다(여기서는 모델이 없어 원문 안내만)."""
        from unittest.mock import patch

        from agent.agents import plain_terms as P

        laws = {**self.law("소상공인", "원문 가"), **self.law("중소기업", "원문 나")}
        hashes = {"소상공인": P.text_hash("원문  가"), "중소기업": P.text_hash("원문 나")}
        table = {k: {**e, "text_hash": hashes.get(e["term"], "")} if e.get("law") else e for k, e in P.load_plain_terms().items()}
        with patch.object(P, "load_plain_terms", lambda: table):
            text, done, calls, cards = self.ask("소상공인이랑 중소기업은 뭐가 달라?", laws, cards=True)
            self.assertEqual(cards, ["소상공인", "중소기업"])
            self.assertTrue(text.startswith("소상공인은") and "\n\n중소기업은" in text and text.endswith(P.LAW_FOOTER))
            self.assertEqual((done["outcome"], done["reason_code"], calls), ("answered", None, []))
            text, done, _ = self.ask("중소기업이 뭐야?", self.law("중소기업", "바뀐 원문"))
            self.assertNotIn(P.LAW_FOOTER, text)
            self.assertEqual(done["reason_code"], "SERVICE_DEGRADED")

    def test_two_terms_in_other_words(self):
        """말이 조금 달라도 두 용어의 차이면 풀이집으로 답한다. 모델에 맡기면 한쪽만 설명하고 법 이름을 지어냈다(2026-12-28)."""
        from agent.agents.plain_terms import asked, compared

        for q in ("소상공인이랑 중소기업은 법적으로 뭐가 달라?", "소상공인과 중소기업은 서로 어떻게 달라?", "소상공인과 중소기업의 정확한 차이가 뭐야?"):
            self.assertEqual(names(asked(q) or compared(q)), ["소상공인", "중소기업"], q)
        self.assertEqual(names(asked("소상공인이랑 중소기업은 법적으로 뭐가 달라?")), ["소상공인", "중소기업"])
        for q in ("소상공인과 중소기업이 신청할 공고 알려줘", "중소기업은 뭐가 달라?", "소상공인, 중소기업, 벤처기업 차이"):
            self.assertEqual(compared(q), [], q)

    def test_made_up_law_and_citation(self):
        from agent.agents.definition import one_citation, unknown_law

        laws = {"중소기업기본법", "소상공인기본법", "농업ㆍ농촌 및 식품산업 기본법", "마을기업 육성 및 지원에 관한 법률"}
        self.assertTrue(unknown_law("소상공인은 「소상공인 육성 및 지원에 관한 법률」에서 정합니다.", laws))
        for t in ("중소기업기본법 시행령에 기준이 있습니다.", "농업·농촌 및 식품산업 기본법에 따릅니다.", "마을기업 육성 및 지원에 관한 법률에 따릅니다.", "신청 방법은 공고를 보세요."):
            self.assertFalse(unknown_law(t, laws), t)
        self.assertEqual(one_citation("나뉩니다 [def#소기업과 중기업의 구분]. ", "중소기업"), "나뉩니다 [def#중소기업]. ")
        self.assertEqual(one_citation("가 [def#가][def#나 다].", "가"), "가 [def#가].")
        self.assertEqual(one_citation("표시 없음", "가"), "표시 없음")

    def test_model_answer_drops_made_up_law(self):
        """모델이 원문으로 설명할 때도 지어낸 법 이름 문장은 빼고, 표시는 넘겨준 용어로 맞춘다."""
        import asyncio

        from agent.agents.definition import build_definition
        from tests.test_verdict_summary import Router

        def ask(parts):
            async def go():
                g = build_definition(Router(parts), lambda: self.law("중소기업", "바뀐 원문"))
                return [e async for e in g.astream({"question": "중소기업이 뭐야?"}, stream_mode="custom")]

            ev = asyncio.run(go())
            return "".join(e["text"] for e in ev if e["type"] == "token"), [e["code"] for e in ev if e["type"] == "banner"], ev[-1]["outcome"]

        made_up = "소상공인은 소상공인 육성 및 지원에 관한 법률에서 정합니다. "
        text, banners, outcome = ask(["규모로 나눕니다 [def#소기업과 중기업의 구분]. ", made_up, "세부 기준은 시험법 시행령에 있습니다 [def#중소기업]."])
        self.assertIn("규모로 나눕니다 [def#중소기업].", text)
        self.assertIn("시험법 시행령", text)
        self.assertNotIn("육성 및 지원", text)
        self.assertEqual((banners, outcome), ([], "answered"))
        self.assertIn("정의 원문을 위에", ask([made_up])[0])  # 남은 문장이 없어도 빈 답은 아니다

    def test_unknown_term(self):
        """뜻을 콕 집어 물었는데 모르는 말이면 공고 조건을 뜻처럼 답하지 않는다. '뭐야'는 사업 이름일 수 있어 공고에서 찾는다."""
        text, done, calls = self.ask("가나다라 뜻이 뭐야?", agent="definition")
        self.assertIn("뜻풀이는 아직 준비되어 있지 않습니다", text)
        self.assertEqual((done["outcome"], done["reason_code"], calls), ("held", "NO_DEFINITION", []))
        self.assertEqual(len(self.ask("초기창업패키지가 뭐야?", agent="definition")[2]), 1)
        self.assertEqual(len(self.ask("가나다라 뜻이 뭐야?", agent="definition", notice_id="N1")[2]), 1)  # 공고를 보고 있으면 그 공고에서 찾는다


if __name__ == "__main__":
    unittest.main()
