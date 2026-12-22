"""설명 문장 형식 점검(agent/text_quality.py, 2026-12-22, 장애 정답표 M07). 네트워크 없이 돈다."""
import unittest

from agent.text_quality import GARBLED, garbled, sentence_check

GARBAGE = "### 모델 출력 손상 {{{ ]]] \\u0000 깨진 응답 ### "


class TestGarbled(unittest.TestCase):
    def test_injected_garbage_is_garbled(self):
        self.assertTrue(garbled(GARBAGE))

    def test_each_rule(self):
        self.assertTrue(garbled("정상처럼 보이지만\x00제어 문자"))       # 제어 문자
        self.assertTrue(garbled("신청 기간은 \\u0000 입니다"))            # 이스케이프를 글자로 적음
        self.assertTrue(garbled("결과 {{{ 그리고 ]]] 끝"))               # 괄호 덩어리 두 곳
        self.assertTrue(garbled("@@##$$%%^^&&**!!~~"))                  # 글자가 거의 없음

    def test_normal_sentences_pass(self):
        ok = [
            "신청 자격은 공고일 기준 서울 소재 창업 3년 이내 기업입니다 [KSTARTUP:1#age].",
            "지원 금액은 최대 1,000만 원이며, 접수는 2026.12.31(수) 18:00까지입니다.",
            "- 사업자등록증 사본 1부",
            "| 항목 | 내용 |",
            "|---|---|",
            "자세한 내용은 https://www.k-startup.go.kr/ 에서 확인하세요.",
            "Q&A: 예비창업자도 신청할 수 있나요? 네, 가능합니다.",
            "### 신청 방법",
            "판정: 확인 필요(NEEDS_CHECK)",
            "",
        ]
        for s in ok:
            self.assertFalse(garbled(s), s)

    def test_sentence_check_runs_guard_after_format(self):
        seen = []

        def guard(t):
            seen.append(t)
            return "FORBIDDEN" if "보장" in t else None

        check = sentence_check(guard)
        self.assertEqual(check(GARBAGE), GARBLED)
        self.assertEqual(check("선정을 보장합니다."), "FORBIDDEN")
        self.assertIsNone(check("원문을 확인해 주세요."))
        self.assertNotIn(GARBAGE, seen)  # 깨진 문장은 가드(모델 점검 포함)까지 보내지 않는다


if __name__ == "__main__":
    unittest.main()
