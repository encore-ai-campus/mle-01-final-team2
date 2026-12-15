"""공고를 지목한 질문의 근거 기준(SCOPED_DENSE_MIN) 시험. 네트워크·모델·데이터 없이 돈다.

2026-12-15 운영에서 본 문제를 재현한다: ft-nat 임베딩에서는 지목 공고의 정답 청크도 유사도 0.05~0.29라
옛 기준 0.30에 걸려 "근거 없음"으로 거절됐다. 지목 공고 안에서는 문턱 없이 청크를 답 단계로 넘긴다.

실행: python -m unittest tests.test_notice_qa_scoped_gate -v
"""
import importlib.util
import unittest
from unittest import mock

from tests.test_notice_qa_intent import CHUNKS, META, NID, run

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("openai", "langgraph", "yaml", "numpy"))


class LowDenseRetriever:
    """하이브리드 검색이지만 벡터 유사도가 모두 낮다(운영 ft-nat에서 지목 공고 청크가 보인 값)."""

    def __init__(self):
        self.chunks = CHUNKS

    def search_detailed(self, query, allowed, top):
        cs = [c for c in CHUNKS if allowed is None or c["notice_id"] in allowed]
        return {"mode": "hybrid", "hits": [{"chunk": c, "score": 0.016 - i * 1e-4, "dense": 0.12} for i, c in enumerate(cs[:top])]}


def done_of(ev):
    return next(e for e in reversed(ev) if e["type"] == "done")


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestScopedGate(unittest.TestCase):
    def build(self):
        from agent.agents.notice_qa import build_notice_qa

        return build_notice_qa(LowDenseRetriever(), None, META.get, lambda: {NID, "N2"}, crag="v1", expand=False)

    def test_scoped_question_uses_notice_chunks_despite_low_similarity(self):
        done = done_of(run(self.build(), "나이 제한이 있나요?", notice_ids=[NID]))
        self.assertNotIn("abstain", done["tools_used"])
        self.assertNotEqual(done.get("reason_code"), "NO_EVIDENCE")
        self.assertIn(f"{NID}#eligibility_api:0", done["context"])
        self.assertTrue(all(c.startswith(NID) for c in done["context"]))  # 지목 공고 밖 청크는 없다

    def test_unscoped_question_still_uses_dense_min(self):
        done = done_of(run(self.build(), "나이 제한이 있나요?"))
        self.assertIn("abstain", done["tools_used"])
        self.assertEqual(done.get("reason_code"), "NO_EVIDENCE")

    def test_old_threshold_restores_previous_behavior(self):
        with mock.patch("agent.agents.notice_qa.SCOPED_DENSE_MIN", 0.30):
            done = done_of(run(self.build(), "나이 제한이 있나요?", notice_ids=[NID]))
        self.assertIn("abstain", done["tools_used"])


if __name__ == "__main__":
    unittest.main()
