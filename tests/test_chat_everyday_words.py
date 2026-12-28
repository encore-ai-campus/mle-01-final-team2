"""챗봇이 일상어 질문에 '없음'으로 잘못 답하지 않게(2026-12-28): 마감·금액 조건 읽기, 막혔을 때 한 번 다시 읽기."""
import asyncio
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from agent.graph import _context, answer_messages, build_graph, denies_value, run_events
from agent.llm import LLMError
from agent.reread import Reread, reread
from tools.graphrag import label_eval
from tools.graphrag.ask_limits import parse
from tools.graphrag.engine import Engine
from tools.graphrag.evaluator import Profile

TODAY = date(2026, 12, 28)  # 월요일


class TestLimits(unittest.TestCase):
    def test_deadline(self):
        for q, lo, hi in [("이번 주에 마감하는 창업 공고 알려줘", "2026-12-28", "2027-01-03"), ("마감이 다음 주인 공고", "2027-01-04", "2027-01-10"),
                          ("다음 달 마감인 지원사업", "2027-01-01", "2027-01-31"), ("3일 안에 접수 끝나는 것만", "2026-12-28", "2026-12-31"),
                          ("마감까지 2주도 안 남은 공고", "2026-12-28", "2027-01-11"), ("접수 마감이 3월인 거 있어?", "2027-03-01", "2027-03-31"),
                          ("신청은 4월까지 가능한 사업", "2026-12-28", "2027-04-30"), ("2027년 12월 마감 공고 있어?", "2027-12-01", "2027-12-31"), ("2월 28일까지 마감인 공고", "2026-12-28", "2027-02-28"), ("12월 31일 마감 공고", "2026-12-31", "2026-12-31"),
                          ("신청 마감 오늘까지인 거", "2026-12-28", "2026-12-28"), ("올해까지 신청할 수 있는 지원", "2026-12-28", "2026-12-31"),
                          ("마감 임박한 정부지원사업", "2026-12-28", "2027-01-04"), ("청년 지원사업, 신청 마감 며칠 안 남은 거", "2026-12-28", "2027-01-04"), ("담달 마감하는거", "2027-01-01", "2027-01-31"),
                          ("12월 마감 공고", "2026-12-28", "2026-12-31"), ("접수 마감까지 30일 이상 남은 공고", "2027-01-27", "None")]:
            x = parse(q, TODAY)
            self.assertEqual((str(x.due_from), str(x.due_to)), (lo, hi), q)

    def test_amount(self):
        for q, won in [("1억 넘게 지원해주는 공고 있어?", 10**8), ("1억 5천만원 이상 지원", 15 * 10**7), ("지원금 3천만 원 이상이면 좋겠고", 3 * 10**7),
                       ("최소 2천만 원짜리로 찾아줘", 2 * 10**7), ("500만 원 이상인 공고", 5 * 10**6)]:
            self.assertEqual(parse(q, TODAY).min_won, won, q)

    def test_not_a_limit(self):
        for q in ["소상공인 지원사업 공고, 신청 마감이 언제야?", "매출 1억 이상인 기업 지원사업", "이번 주 창업 교육", "창업한 지 3년 안에 받는 지원", "12월 1일에 창업했어", "창업 3개월 이내 신청 가능한 공고", "신청하고 3일 안에 결과 나오는 사업", "이번 달까지 폐업 신고하면 신청 가능한 거 있어?", "이번 주에 접수 시작하는 공고",
                  "이번 주 마감 아닌 공고", "자부담 1천만원 이상인 사업 빼줘", "1억 이상 매출인 기업이 신청할 수 있는 공고", "1억 이상 투자 받아야 신청되는 공고 있어?", "최소 1억 매출이 필요한 공고",
                  "대출 5천만원 이상 받은 사람도 신청 가능해?", "500만원 이상 1천만원 이하 지원금", "5월 마감된 공고", "2월 30일 마감 공고", "마감까지 9999999999999일 이상 남은 공고 있어?", "청년 창업 지원금 알려줘"]:
            x = parse(q, TODAY)
            self.assertFalse(x, q)
            self.assertEqual(x.text, q)

    def test_unknown_value_is_not_a_match(self):
        due, won, left = parse("이번 주 마감 공고", TODAY), parse("1억 이상 공고", TODAY), parse("마감까지 30일 이상 남은 공고", TODAY)
        self.assertFalse(due.ok({"deadline": None}))
        self.assertTrue(due.ok({"deadline": "2026-12-31"}))
        self.assertFalse(won.ok({"support_amount_max": None}))
        self.assertTrue(left.ok({"deadline": None}))
        self.assertFalse(left.ok({"deadline": "2026-12-31"}))

    def test_over_and_at_least(self):
        n = {"support_amount_max": 10**8}
        self.assertFalse(parse("1억 넘게 지원해주는 공고", TODAY).ok(n))
        self.assertTrue(parse("1억 이상 지원해주는 공고", TODAY).ok(n))

    def test_values_for_the_answer(self):
        """마감·금액을 말한 질문에만, 그 공고의 값을 설명 모델에 넘긴다."""
        n = {"support_amount_max": 15 * 10**7, "deadline": "2026-12-31"}
        for q, want in [("1억 넘게 지원해주는 공고", {"최대 지원 금액": "1억 5,000만원"}), ("이번 주 마감 공고", {"마감일": "2026-12-31"}),
                        ("창업 지원금 큰 순으로", {"최대 지원 금액": "1억 5,000만원"}), ("창업 공고 알려줘", {})]:
            self.assertEqual(parse(q, TODAY).values(n), want, q)
        self.assertEqual(parse("창업 지원금 큰 순으로", TODAY).values({"support_amount_max": None}), {})

    def test_answer_does_not_deny_a_known_amount(self):
        values = {"N1": {"최대 지원 금액": "2억원"}}
        for t in ["제공된 공고 목록에는 지원 금액이 명시되어 있지 않아 1억 원을 넘게 지원해주는 공고가 있는지 판단할 수 없습니다.",
                  "지원 금액이 적혀 있지 않습니다.", "지원 금액은 알 수 없습니다.", "지원 한도를 확인할 수 없습니다."]:
            self.assertTrue(denies_value(t, values), t)
            self.assertFalse(denies_value(t, None), t)
        for t in ["최대 지원 금액은 2억원입니다.", "마감일이 적혀 있지 않습니다.", "- **가 공고**: 지원 금액이 적혀 있지 않습니다.", "지원 금액은 공고 원문에서 확인해 주세요.",
                  "업종 제한은 알 수 없습니다."]:
            self.assertFalse(denies_value(t, values), t)

    def test_values_reach_the_prompt_only_when_asked(self):
        rows = [{"notice_id": "N1", "title": "가 공고", "verdict": "NEEDS_CHECK"}]
        self.assertEqual(_context(rows, [], {"N1": {"최대 지원 금액": "2억원"}})["notices"][0]["공고에서 읽은 값"], {"최대 지원 금액": "2억원"})
        self.assertNotIn("공고에서 읽은 값", _context(rows)["notices"][0])
        self.assertEqual(answer_messages("{}", "질문", False), answer_messages("{}", "질문", False, values=False))
        rule = answer_messages("{}", "질문", False, values=True, picked="이번 주 마감만 골랐습니다.")[0]["content"]
        self.assertIn("공고에서 읽은 값", rule)
        self.assertIn("고른 기준: 이번 주 마감만 골랐습니다.", rule)
        self.assertNotIn("고른 기준", answer_messages("{}", "질문", False, values=True)[0]["content"])

    def test_note_says_unknown_values_are_left_out(self):
        self.assertIn("지원 금액을 읽지 못한 공고는 뺐으니", parse("1억 넘게 지원해주는 공고", TODAY).note)
        self.assertIn("융자·보증 한도일 수도", parse("1억 넘게 지원해주는 공고", TODAY).note)
        self.assertNotIn("융자", parse("이번 주 마감 공고", TODAY).note)
        self.assertEqual(parse("창업 공고", TODAY).note, "")

    def test_note_is_always_shown(self):
        """공고가 한 건이거나 0건이거나 설명 모델이 없어도 어떤 조건으로 골랐는지 보인다."""
        note = parse("이번 주 마감 공고", TODAY).note
        one = {"notice_id": "N1", "title": "공고", "verdict": "NEEDS_CHECK", "reasons": [], "conditions": []}
        for results in ([one], []):
            async def go(results=results):
                g = build_graph(lambda **kw: {"results": results, "evaluated": 1, "limits": note}, None)
                return [e async for e in run_events(g, {"question": "이번 주 마감 공고", "profile": {"founder_age": 30}})]
            self.assertIn(note, "".join(str(e) for e in asyncio.run(go())))


class Router:
    def __init__(self, out):
        self.out, self.calls = out, []

    async def generate(self, role, messages, schema=None):
        self.calls.append((role, messages))
        if isinstance(self.out, Exception):
            raise self.out
        return SimpleNamespace(parsed=self.out)


class TestReread(unittest.TestCase):
    def test_outcomes(self):
        for out, want in [(Reread(seeks_support=True, words=" 고용  장려금 "), "고용 장려금"), (Reread(seeks_support=True), ""),
                          (Reread(seeks_support=False, words="학원비"), None), (LLMError("x"), None)]:
            self.assertEqual(asyncio.run(reread(Router(out), "지원해주는 공고 있어?")), want)
        self.assertIsNone(asyncio.run(reread(Router(Reread(seeks_support=True)), "나 요즘 힘들어")))  # 목록을 달라는 말이 없으면 빈 검색어를 쓰지 않는다
        self.assertIsNone(asyncio.run(reread(None, "질문")))

    def search(self, out, codes=("NO_MATCH", "NO_TOPIC_MATCH")):
        asked = []

        def judge(**kw):
            asked.append(kw)
            return {"results": [], "evaluated": 3, "reason_codes": list(codes)}

        async def go():
            return [e async for e in run_events(build_graph(judge, router), {"question": "직원 뽑으면 지원해주는 거 있어?", "profile": {"founder_age": 30}})]
        router = Router(out)
        asyncio.run(go())
        return asked, router.calls

    def test_blocked_question_is_searched_once_more(self):
        asked, calls = self.search(Reread(seeks_support=True, words="고용 장려금"))
        self.assertEqual([k.get("search_for") for k in asked], [None, "고용 장려금"])
        self.assertEqual(asked[1]["question"], "직원 뽑으면 지원해주는 거 있어?")
        self.assertNotIn("founder_age", str(calls))  # 이용자 조건은 모델에 보내지 않는다

    def test_unrelated_or_other_reason_is_not_searched_again(self):
        self.assertEqual(len(self.search(Reread(seeks_support=False))[0]), 1)
        asked, calls = self.search(Reread(seeks_support=True, words="고용"), codes=("NO_MATCH",))
        self.assertEqual((len(asked), calls), (1, []))


class TestGate(unittest.TestCase):
    """바꾼 말은 이웃한 두 낱말이나 긴 낱말 하나만 맞아도 찾고, 하나도 안 맞으면 그대로 막는다."""

    def ask(self, question="질문", ok=(), **kw):
        e = Engine.__new__(Engine)
        e.rg, e._live, e._as_of = label_eval.rg(), False, TODAY
        rows = [("N0", "2026-12-30", None), ("N1", "2027-02-01", 5 * 10**8), ("N2", None, 10**8)]
        e.by_id = {i: {"notice_id": i, "source": "BIZINFO", "title": i, "deadline": d, "support_amount_max": w} for i, d, w in rows}
        judged = [{"notice_id": i, "verdict": "NEEDS_CHECK", "structured": "UNKNOWN", "reasons": [], "conditions": [], "requirements": []} for i in e.by_id]
        search = lambda q, allowed, top: [(1.0, {"notice_id": i}) for i in sorted(allowed)]
        with patch.object(Engine, "evaluate_all", return_value=judged):
            res = e.query(Profile(), question, 5, search=search, match_check=lambda q, a: {"no_match": q not in ok}, **{"fit_first": True, **kw})
        return [r["notice_id"] for r in res["results"]]

    def test_parts(self):
        self.assertTrue(self.ask(ok={"온라인 판로"}, search_for="온라인 판로 해외 진출"))
        self.assertTrue(self.ask(ok={"판로개척"}, search_for="판로개척 홍보"))
        self.assertFalse(self.ask(search_for="수중 문화유산 기록"))
        self.assertFalse(self.ask(ok={"소상공인", "환경개선 소상공인"}, search_for="점포 환경개선 소상공인"))  # 신청자 낱말만 맞은 것은 맞은 것이 아니다
        self.assertTrue(self.ask(search_for=""))  # 주제 없이 공고를 찾는 질문

    def test_limits_filter_notices_only_in_chat(self):
        self.assertEqual(self.ask("이번 주에 마감하는 공고 알려줘", ok={"공고 알려줘"}), ["N0"])
        self.assertEqual(self.ask("창업 지원금 큰 순으로 보여줘", ok={"창업 으로 보여줘", "창업 보여줘", "창업"})[0], "N1")  # 주제가 있어도 금액순
        self.assertEqual(self.ask("최소 1억 공고 알려줘", ok={"공고 알려줘"}), ["N1", "N2"])
        self.assertEqual(self.ask("이번 주에 마감하는 공고 알려줘", ok={"이번 주에 마감하는 공고 알려줘"}, fit_first=False), ["N0", "N1", "N2"])


if __name__ == "__main__":
    unittest.main()
