"""판정 설명의 건수·전체를 말하는 문장이 실제 판정과 맞는지(2026-12-24).

운영에서 판정 5건(충족 3, 확인 필요 2) 중 앞의 3건만 모델에 넘겨 "모두 조건 충족"이라는 설명이 나갔다.
"""
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("openai", "langgraph", "fastapi", "httpx", "yaml"))
BAD = ["제공된 공고들은 모두 조건 충족(참고) 판정이 나왔습니다. ", "각 공고별 확인이 필요한 조건은 없습니다. "]
FINE = "가 사업은 업력 조건을 모두 충족합니다."


def result(n: int, verdict: str) -> dict:
    status = {"ELIGIBLE": "SATISFIED", "NOT_ELIGIBLE": "UNSATISFIED"}.get(verdict, "UNKNOWN")
    return {"notice_id": f"BIZINFO:{n}", "title": f"{'가나다라마'[n]} 사업", "verdict": verdict, "structured": "UNKNOWN", "reasons": [],
            "source": "BIZINFO", "detail_url": f"https://example.org/{n}", "fetched_at": "2026-12-24T10:00:00+09:00", "deadline": None,
            "conditions": [{"cond_id": f"BIZINFO:{n}#a", "attribute": "business_age_years", "status": status, "strength": "hard",
                            "reason": "업력", "evidence": "7년 미만", "path": None, "flags": []}]}


class Handle:
    provider, fallback_depth, degraded = "vllm_primary", 0, False
    usage: dict = {}

    def __init__(self, parts):
        self.parts = parts

    async def tokens(self):
        for p in self.parts:
            yield p


class Router:
    providers: dict = {}

    def __init__(self, parts):
        self.parts, self.calls = parts, []

    async def open_stream(self, task, messages, **kw):
        self.calls.append(messages)
        return Handle(self.parts)


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·fastapi·httpx·pyyaml이 필요하다")
class TestVerdictSummary(unittest.TestCase):
    def ask(self, verdicts, parts, profile=None, question="내 조건으로 신청 가능한 공고 찾아줘", **req):
        from agent.graph import build_graph
        from tests.test_agent import fake_judge, run

        self.router = Router(parts)
        ev = run(build_graph(fake_judge([result(i, v) for i, v in enumerate(verdicts)]), self.router),
                 question=question, profile={"business_age_years": 2} if profile is None else profile, **req)
        return "".join(e["text"] for e in ev if e["type"] == "token"), ev

    def test_production_case(self):
        text, ev = self.ask(["ELIGIBLE"] * 3 + ["NEEDS_CHECK"] * 2, [*BAD, FINE], defer_content=True)
        self.assertNotIn("모두 조건 충족", text)
        self.assertNotIn("확인이 필요한 조건은 없", text)
        self.assertIn("공고 5건 중 조건 충족(참고) 3건, 기본 조건 확인 필요 2건", text)
        self.assertIn(FINE, text)  # 공고 하나를 설명한 문장은 남는다
        self.assertEqual(len(self.router.calls), 1)  # 문장만 빼고 모델을 다시 부르지 않는다
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_follow_up_sentence_is_dropped_too(self):
        text, _ = self.ask(["ELIGIBLE"] * 3 + ["NEEDS_CHECK"], [BAD[0], "확인이 필요한 조건은 없습니다. ", FINE])
        self.assertNotIn("없습니다", text)
        self.assertIn(FINE, text)

    def test_prompt_rule_is_not_shown(self):
        """운영에서 판정 설명 대신 지시문 5번이 그대로 나갔다(2027-01-02)."""
        from agent.graph import SYSTEM_PROMPT, echoes_verdict_rule

        rule = next(x for x in SYSTEM_PROMPT.split("\n") if x.startswith("5."))
        text, ev = self.ask(["NEEDS_CHECK"], [x + ". " for x in rule.split(". ")])
        self.assertNotIn("120자", text)
        self.assertNotIn("원문 문단을 통째로", text)
        self.assertIn("아래 판정 근거에", text)  # 남은 설명이 없으면 근거를 보라고 안내한다
        self.assertEqual(ev[-1]["outcome"], "answered")
        text, _ = self.ask(["NEEDS_CHECK"], [rule[3:60] + ". ", "부산에 사업장이 있는지 확인해 주세요. "])
        self.assertIn("부산에 사업장이", text)
        self.assertNotIn("120자", text)
        for fine in ("업력이 5년이라 3년 이하인 공고 기준을 넘습니다.", "부산에 사업장이 있고 상시근로자가 30인 미만인 제조업체인지 확인해 주세요.",
                     "제외 대상은 공고 원문에서 확인해 주세요.", "최종 판단은 주관 기관이 합니다."):
            self.assertFalse(echoes_verdict_rule(fine), fine)

    def test_true_statement_is_kept(self):
        text, _ = self.ask(["ELIGIBLE"] * 3, BAD)
        self.assertIn("공고 3건 중 조건 충족(참고) 3건입니다.", text)
        self.assertIn("모두 조건 충족", text)
        self.assertNotIn("아래 설명은", text)  # 모두 설명했으면 붙이지 않는다

    def test_all_sentences_dropped_still_answers(self):
        text, ev = self.ask(["ELIGIBLE", "NOT_ELIGIBLE"], BAD[:1])
        self.assertEqual(text, "공고 2건 중 조건 충족(참고) 1건, 조건 미충족 1건입니다. ")
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_basic_met_is_counted_like_the_list(self):
        from agent.graph import verdict_summary

        rows = [result(0, "ELIGIBLE"), {**result(1, "NEEDS_CHECK"), "basic_met": True}, result(2, "NEEDS_CHECK")]
        self.assertEqual(verdict_summary(rows), "공고 3건 중 조건 충족(참고) 1건, 기본 조건 충족 1건, 기본 조건 확인 필요 1건입니다. ")

    def test_single_notice_has_no_count(self):
        text, _ = self.ask(["NEEDS_CHECK"], [FINE])
        self.assertEqual(text, FINE)

    def test_browse_does_not_lead_with_verdicts(self):
        text, ev = self.ask(["ELIGIBLE", "NEEDS_CHECK"], [FINE], profile={}, question="예비창업자가 받을 수 있는 지원사업 알려줘")
        self.assertTrue(text.startswith(FINE + "\n\n"))  # 뒤에는 '내 조건' 안내만 붙는다
        self.assertNotIn("공고 2건 중", text)
        self.assertEqual({e.get("source") for e in ev if e["type"] == "token"}, {None})  # 화면에서 한 답으로 이어진다

    def test_none_available_contradicts_the_count(self):
        """운영에서 '기본 조건 충족 2건' 바로 뒤에 '신청할 수 있는 사업은 없습니다'가 나왔다(2026-12-28)."""
        from agent.grounding import overall_conflict as f

        bad = "제공된 공고 중 '수출 처음 하는 서울 스타트업'이 신청할 수 있는 사업은 없습니다. "
        text, _ = self.ask(["NEEDS_CHECK"] * 5, [bad, FINE], question="수출 처음 하는 서울 스타트업이 신청할 만한 지원사업 추천해줘")
        self.assertNotIn("없습니다", text)
        self.assertIn(FINE, text)
        some, none = [result(0, "NEEDS_CHECK"), result(1, "NOT_ELIGIBLE")], [result(0, "NOT_ELIGIBLE"), result(1, "NOT_ELIGIBLE")]
        for t in (bad, "현재 신청 가능한 공고가 없습니다.", "추천할 만한 지원사업은 없습니다.", "질문에 맞는 공고는 없습니다."):
            self.assertTrue(f(t, some), t)
            self.assertFalse(f(t, none), t)
        for t in ("신청 가능으로 확정된 공고는 없습니다.", "신청할 수 있는 사업인지 공고에서 확인해 주세요.", "가 사업은 신청할 수 있는 지역 제한이 없습니다.",
                  "신청할 수 있는 기간이 얼마 없습니다."):
            self.assertFalse(f(t, some), t)

    def test_overall_conflict(self):
        from agent.grounding import overall_conflict as f

        mixed = [result(0, "ELIGIBLE"), result(1, "NEEDS_CHECK")]
        for t in ("모든 공고가 조건을 충족합니다.", "5건 모두 조건 충족입니다.", "공고들은 모두 확인 필요입니다.", "공고는 전부 조건 미충족입니다."):
            self.assertTrue(f(t, mixed), t)
        for t in ("가 사업은 조건을 모두 충족합니다.", "모든 조건을 충족합니다 [BIZINFO:0#a].", "모든 공고가 조건을 충족한 것은 아닙니다.",
                  "모든 공고는 원문을 확인해 주세요.", "각 공고의 마감일을 확인해 주세요.", "업력 조건을 확인해야 합니다."):
            self.assertFalse(f(t, mixed), t)
        self.assertFalse(f("공고들은 모두 확인 필요입니다.", [result(0, "NEEDS_CHECK"), result(1, "NEEDS_CHECK")]))

    def test_none_fit_claim_is_dropped_when_some_fit(self):
        """충족 공고가 있는데 "없습니다"라고 한 문장(2026-12-28 사용자 제보)."""
        from agent.grounding import overall_conflict as f

        some = [result(0, "NEEDS_CHECK"), result(1, "ELIGIBLE")]
        basic = [result(0, "NEEDS_CHECK"), {**result(1, "NEEDS_CHECK"), "basic_met": True}]
        none = [result(0, "NEEDS_CHECK"), result(1, "NEEDS_CHECK")]
        for t in ("조건을 충족한 공고가 없습니다.", "조건을 모두 충족하는 공고는 현재 없습니다."):
            self.assertTrue(f(t, some), t)
            self.assertFalse(f(t, none), t)
        self.assertTrue(f("신청할 수 있는 사업은 없습니다.", basic))
        self.assertTrue(f("기본 조건을 충족한 공고는 없습니다.", basic))
        self.assertFalse(f("조건을 모두 충족한 공고는 없습니다.", basic))  # 기본 조건 충족만 있으면 맞는 말
        self.assertFalse(f("업력 조건을 충족하는지 확인해야 합니다.", some))

    def test_totals_lead_and_model_sees_basic_met(self):
        from agent.graph import _context, judged_totals, verdict_summary

        rows = [result(0, "ELIGIBLE"), {**result(1, "NEEDS_CHECK"), "basic_met": True}]
        res = {"counts": {"ELIGIBLE": 2, "NEEDS_CHECK": 30, "NOT_ELIGIBLE": 8}, "basic_met_count": 10, "results": rows, "asks_fit": True}
        self.assertEqual(verdict_summary(rows, judged_totals(res)),
                         "입력한 조건으로 공고 40건을 판정한 결과 조건 충족(참고) 2건, 기본 조건 충족 10건, 기본 조건 확인 필요 20건, 조건 미충족 8건입니다. "
                         "이 가운데 2건(조건 충족(참고) 1건, 기본 조건 충족 1건)을 보여 드립니다. ")
        self.assertEqual(judged_totals({**res, "asks_fit": False}), {})
        self.assertEqual([n["verdict"] for n in _context(rows)["notices"]], ["조건 충족(참고)", "기본 조건 충족"])
        none = verdict_summary(rows[1:], {"ELIGIBLE": 0, "BASIC_MET": 10, "NEEDS_CHECK": 20, "NOT_ELIGIBLE": 0})
        self.assertIn("조건 충족(참고) 0건, 기본 조건 충족 10건", none)  # 충족 공고를 물었는데 없으면 없다고 숫자로 보인다

    def test_fit_question_picks_met_notices_first(self):
        """낱말이 하나도 겹치지 않는 충족 공고도 '충족하는 공고' 질문에서 맨 앞에 온다. 주제를 물으면 그 주제에서 찾는다."""
        from unittest.mock import patch

        from tools.graphrag import label_eval
        from tools.graphrag.engine import Engine
        from tools.graphrag.evaluator import Profile
        from tools.graphrag.no_match import asks_fit, core_query

        def ev(i, verdict):
            return {"notice_id": f"N{i}", "verdict": verdict, "structured": "PASS" if verdict == "ELIGIBLE" else "UNKNOWN", "reasons": ["UNKNOWN_CONDITION"], "conditions": [], "requirements": []}

        e = Engine.__new__(Engine)
        e.by_id = {f"N{i}": {"source": "BIZINFO", "title": f"공고 {i}"} for i in range(9)}
        judged = [ev(i, "ELIGIBLE" if i == 8 else "NEEDS_CHECK") for i in range(9)]
        words = [(9.0 - i, {"notice_id": f"N{i}"}) for i in range(5)]  # 검색은 충족 공고(N8)를 찾지 못한다
        with patch.object(Engine, "evaluate_all", return_value=judged):
            def ids(q, **kw):
                return [r["notice_id"] for r in e.query(Profile(), q, 5, search=lambda *a, **k: words, **kw)["results"]]

            e.rg, e._live = label_eval.rg(), True
            for q in ("내 조건을 충족하는 공고 알려줘", "조건을 모두 충족한 공고가 뭐야?", "내 조건으로 신청 가능한 공고 찾아줘"):
                self.assertTrue(asks_fit(q), q)
                self.assertEqual(core_query(q), "", q)
                self.assertEqual(ids(q, fit_first=True)[0], "N8", q)
            self.assertEqual(ids("내 조건을 충족하는 공고 알려줘"), ["N0", "N1", "N2", "N3", "N4"])  # 공고 찾기 화면은 그대로
            self.assertNotIn("N8", ids("내 조건에 맞는 수출 공고 알려줘", fit_first=True))
            # 주제를 물어도 같은 지역 확인 필요 공고(N0)보다 전국 충족 공고(N8)가 먼저다. 관련이 적은 충족 공고(N7)는 올라오지 않는다
            words[:] = [(9.0, {"notice_id": "N0"}), (7.0, {"notice_id": "N8"}), (1.0, {"notice_id": "N7"})]
            judged[7] = ev(7, "ELIGIBLE")
            e.by_id["N0"]["title"] = "[서울] 수출 지원"
            for nid, n in e.by_id.items():
                n["notice_id"] = nid
            got = [r["notice_id"] for r in e.query(Profile(region="REGION:1100000000"), "내 조건에 맞는 수출 공고", 5, search=lambda *a, **k: words, fit_first=True)["results"]]
            self.assertEqual(got, ["N8", "N0", "N7"])
            words[2:] = [(4.0, {"notice_id": "N3"}), (1.0, {"notice_id": "N7"})]  # 관련이 적은 공고끼리는 판정이 아니라 관련도 순이다
            got = [r["notice_id"] for r in e.query(Profile(region="REGION:1100000000"), "내 조건에 맞는 수출 공고", 5, search=lambda *a, **k: words, fit_first=True)["results"]]
            self.assertEqual(got, ["N8", "N0", "N3", "N7"])
            self.assertEqual(ids("서울에서 창업 2년 차인데 신청할 만한 지원사업 알려줘", fit_first=True)[:2], ["N7", "N8"])  # 화면 기본 예시: 주제가 없다
        self.assertFalse(asks_fit("수출 지원사업 추천해줘"))


@unittest.skipUnless(HAS_DEPS, "agent 의존성 없음")
class ReviewFixesTest(unittest.TestCase):
    """코드 검수에서 나온 경우(2026-12-28)."""

    def test_denial_direction(self):
        from agent.grounding import overall_conflict as f
        ok, basic = {"verdict": "ELIGIBLE"}, {"verdict": "NEEDS_CHECK", "basic_met": True}
        self.assertTrue(f("조건에 맞는 지원사업을 찾지 못했습니다.", [ok, ok]))
        self.assertTrue(f("조건을 충족한 공고가 없습니다.", [ok]))
        self.assertFalse(f("조건을 충족하지 못한 공고가 없습니다.", [ok, ok]))
        self.assertFalse(f("모든 공고가 기본 조건을 충족합니다.", [basic, basic]))
        self.assertTrue(f("모든 공고가 조건을 충족합니다.", [basic, basic]))

    def test_raw_inputs_stay_out_of_the_prompt(self):
        from agent.graph import _condition_view
        for given, want in (("입력한 상시 근로자 수 37명, 공고 기준 10 미만", "입력한 상시 근로자 수, 공고 기준 10 미만"),
                            ("입력한 매출액 4억 5천만 원, 공고 기준 100 이하", "입력한 매출액, 공고 기준 100 이하")):
            self.assertEqual(_condition_view({"attribute": "employee_count", "status": "UNSAT", "reason": given, "evidence": ""})["사유"], want)

        age = {"attribute": "business_age_years", "status": "SATISFIED", "reason": "업력 2 LTE 7: 충족", "evidence": ""}
        self.assertIn("2", _condition_view(age)["사유"])  # 업력은 설명에 쓴다

    def test_fit_words(self):
        from tools.graphrag.no_match import asks_fit, core_query
        self.assertEqual(core_query("신청가능한 공고 알려줘"), "")
        for q in ("서울에서 창업 2년 차인데 신청할 만한 지원사업 알려줘", "지원 가능한 사업 있어?"):
            self.assertTrue(asks_fit(q), q)


if __name__ == "__main__":
    unittest.main()
