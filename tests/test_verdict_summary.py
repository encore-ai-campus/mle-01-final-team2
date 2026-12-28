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
        text, _ = self.ask(["ELIGIBLE", "NEEDS_CHECK"], [FINE], profile={}, question="예비창업자가 받을 수 있는 지원사업 알려줘")
        self.assertEqual(text, FINE)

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


if __name__ == "__main__":
    unittest.main()
