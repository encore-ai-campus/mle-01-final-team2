"""화면 조건 없이 물으면 판정 설명 대신 관련 공고 소개(2026-12-15 사용자 결정)."""
import json
import unittest

from agent import graph as g
from agent.graph import BROWSE_DEFER_QUESTION, BROWSE_PROMPT, SYSTEM_PROMPT, answer_messages, condition_hint
from api.services.eligibility import about_notice


class BrowseModeTest(unittest.TestCase):
    def test_browse_uses_intro_prompt(self):
        m = answer_messages("{}", "예비창업자가 받을 수 있는 지원사업 알려줘", False, browse=True)
        self.assertEqual(m[0]["content"], BROWSE_PROMPT)
        self.assertIn("예비창업자가 받을 수 있는 지원사업", m[1]["content"])

    def test_browse_does_not_use_verdict_words(self):
        self.assertIn("판정 말을 쓰지 않는다", BROWSE_PROMPT)

    def test_browse_with_defer_hides_question(self):
        m = answer_messages("{}", "원래 질문", True, browse=True)
        self.assertIn(BROWSE_DEFER_QUESTION, m[1]["content"])
        self.assertNotIn("원래 질문", m[1]["content"])

    def test_profile_given_keeps_verdict_prompt(self):
        self.assertEqual(answer_messages("{}", "q", False)[0]["content"], SYSTEM_PROMPT)


class BrowseContextTest(unittest.TestCase):
    """질문에서 읽은 조건 안내와 모델에 넘기는 글의 크기(2027-01-02)."""

    def test_hint_does_not_ask_again_for_what_the_question_said(self):
        self.assertEqual(condition_hint({"region": "REGION:1100000000", "pre_founder": True}),
                         "질문에 적은 조건(지역, 예비창업 여부)은 반영했습니다. 화면의 '내 조건'에 대표 나이도 넣으면 공고마다 신청할 수 있는지 따져 드립니다.")
        self.assertTrue(condition_hint({}).startswith("화면의 '내 조건'에 지역·업력·대표 나이를 넣으면"))
        self.assertIn("매출·직원 수도", condition_hint({"region": "R", "business_age_years": 2.0, "founder_age": 30}))

    @staticmethod
    def notice(i, conds=1, **kw):
        return {"notice_id": f"B:{i}", "title": f"공고{i}", "verdict": "NEEDS_CHECK", "reasons": [], "unparsed_text": [], **kw,
                "conditions": [{"cond_id": f"auto:{j}", "attribute": "other", "status": "UNSATISFIED" if j == conds - 1 else "SATISFIED",
                                "reason": "사유", "evidence": f"{i}번 공고의 {j}번째 신청 자격 조건 문구입니다"} for j in range(conds)]}

    def test_browse_context_is_small_and_has_no_ids_or_verdicts(self):
        out = g._browse_context([self.notice(i, 105, about="대상: 소상공인 / 지원: 이자") for i in range(3)])
        text = json.dumps(out, ensure_ascii=False)
        self.assertLess(len(text), 1500)
        self.assertIn("지원: 이자", text)
        for x in ("notice_id", "verdict", "status", "B:1"):
            self.assertNotIn(x, text)

    def test_browse_context_leaves_out_exclusions(self):
        n = self.notice(1)
        n["conditions"] = [{"cond_id": "a", "attribute": "other", "status": "UNKNOWN", "reason": "제외 조건: 휴폐업", "evidence": "휴폐업 업체"}]
        self.assertNotIn("휴폐업", json.dumps(g._browse_context([n]), ensure_ascii=False))

    def test_long_notice_is_cut_to_fit_and_says_so(self):
        full = g._context([self.notice(i, 105) for i in range(3)])
        out = g.fit_context(full)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False)), g.CONTEXT_CHARS)
        self.assertEqual(len(full["notices"][0]["conditions"]), 105)
        for n in out["notices"]:
            self.assertIn("UNSATISFIED", [c["status"] for c in n["conditions"]])  # 미충족은 맨 뒤에 있어도 남는다
            self.assertIn("개는 적지 않았다", n["더 있는 조건"])

    def test_ordinary_notice_is_not_touched(self):
        ctx = g._context([self.notice(1, 5)])
        self.assertIs(g.fit_context(ctx), ctx)

    def test_code_writes_the_citation_not_the_model(self):
        rows = {"가 공고": {"about": "대상: 소상공인 / 지원: 대출 이자 2%", "unparsed_text": [{"chunk_id": "BIZINFO:P1#eligibility_api:0", "text": "관내 소상공인으로 대출 이자를 내는 업체"}]}}
        for tail in ("[공고 요약]", '[{"id": 3}]', '[{"id": "3"', "[^1]", "[BIZINFO:P9#a:0]", ""):
            self.assertEqual(g.intro_line(f"- **가 공고**: 관내 소상공인에게 대출 이자를 지원합니다.{tail}", list(rows), None, rows),
                             "- **가 공고**: 관내 소상공인에게 대출 이자를 지원합니다. [BIZINFO:P1#eligibility_api:0]")
        self.assertEqual(g.intro_line("- **가 공고**: 해외 전시회 참가비를 지원합니다.", list(rows), None, rows), "- **가 공고**: 해외 전시회 참가비를 지원합니다.")
        self.assertIsNone(g.intro_line('[^1]: "가 공고"', list(rows), None, rows))

    def test_empty_or_wrong_intro_is_filled_from_the_summary(self):
        rows = {"가 공고": {"about": "대상: 소상공인 / 지원: 대출 이자 2%"}}
        for rest in ("", "대구 소상공인에게 이자를 지원합니다."):  # 공고 글에 없는 지역을 붙인 소개
            self.assertEqual(g.intro_line(f"- **가 공고**: {rest}", list(rows), {"가 공고": "소상공인 대출 이자"}, rows), "- **가 공고**: 대상: 소상공인 / 지원: 대출 이자 2%")

    def test_about_takes_target_and_support(self):
        chunks = [{"section": "title_summary", "text": "공고 이름\n다음과 같이 공고합니다.\n\n☞ 소상공인\n- 관내\n\n☞ 대출 이자 2% 지원\n※ 공고문 참조"}]
        self.assertEqual(about_notice(chunks), "대상: 소상공인 - 관내 / 지원: 대출 이자 2% 지원")
        self.assertEqual(about_notice([{"section": "title_body", "text": "이름\n창업자를 돕습니다."}]), "창업자를 돕습니다.")
        self.assertEqual(about_notice([]), "")


if __name__ == "__main__":
    unittest.main()
