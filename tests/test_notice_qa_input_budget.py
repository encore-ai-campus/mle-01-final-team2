"""답변 입력 길이 상한(2026-12-17). 운영 9B 4,096토큰 초과로 답이 HTTP 400으로 실패하던 문제."""
import json
import unittest

from agent.agents.notice_qa import QA_SYSTEM, _est_tokens, fit_sources

TEXT = "신청자격은 공고일 기준 경기도 내 본사를 둔 중소기업이며 업력 7년 이내인 기업입니다. " * 30  # 1,200자 남짓


def _src(i):
    return {"id": f"BIZINFO:{i}#eligibility:0", "공고": "예시 공고", "구역": "신청자격", "원문": TEXT[:1200]}


class FitSourcesTest(unittest.TestCase):
    def test_short_input_unchanged(self):
        srcs = [_src(0), {**_src(1), "원문": "짧은 원문"}]
        srcs[0]["원문"] = "짧은 원문"
        self.assertEqual(fit_sources(QA_SYSTEM, "뭘 준비해야 돼?", srcs), srcs)

    def test_long_input_drops_lowest_ranked_first(self):
        srcs = [_src(i) for i in range(6)]
        out = fit_sources(QA_SYSTEM, "뭘 준비해야 돼?", srcs, budget=3200)
        self.assertLess(len(out), 6)
        self.assertEqual(out, srcs[: len(out)])  # 앞쪽 근거는 그대로
        total = _est_tokens(QA_SYSTEM) + _est_tokens(json.dumps(out, ensure_ascii=False))
        self.assertLessEqual(total, 3200)

    def test_single_source_is_shortened(self):
        out = fit_sources("가" * 5000, "질문", [_src(0)], budget=3200)
        self.assertEqual(len(out), 1)
        self.assertLess(len(out[0]["원문"]), 1200)

    def test_zero_budget_disables(self):
        srcs = [_src(i) for i in range(6)]
        self.assertEqual(fit_sources(QA_SYSTEM, "q", srcs, budget=0), srcs)


if __name__ == "__main__":
    unittest.main()
