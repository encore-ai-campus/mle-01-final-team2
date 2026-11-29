"""추가 라벨링 공고 고르기(tools/select_label_expansion.py) 시험. 가짜 공고만 쓴다.

실행: python -m unittest tools.test_select_label_expansion -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import select_label_expansion as sl  # noqa: E402


def row(nid, text, src="BIZINFO"):
    return {"notice_id": nid, "source_system": src, "raw_text": text}


LONG = "공고일 기준 서울 소재 중소기업으로 업력 7년 이내인 기업 대상 "


class SelectTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row("S1", LONG + "표본"), row("D1", LONG + "표본"),  # D1은 표본과 원문이 같다
                     row("X1", "짧은 글"), row("X2", "가" * 60),  # 너무 짧음 / 표시말 없음
                     *[row(f"B{i}", LONG + "가" * i) for i in range(12)],
                     *[row(f"K{i}", LONG + "나" * i, "KSTARTUP") for i in range(12)],
                     row("K99", LONG + "나" * 3, "KSTARTUP")]  # K3과 원문이 같다

    def test_exclusions_and_strata(self):
        chosen, meta = sl.select(self.rows, {"S1"}, n=12, seed=1)
        ids = {c["notice_id"] for c in chosen}
        self.assertFalse(ids & {"S1", "D1", "X1", "X2"})
        self.assertFalse({"K3", "K99"} <= ids, "원문이 같은 공고는 하나만")
        self.assertEqual(len(chosen), 12)
        self.assertEqual(sum(1 for c in chosen if c["source_system"] == "BIZINFO"), 6)
        self.assertEqual(meta["excluded"]["대표 표본 100건"], 1)
        self.assertEqual(meta["excluded"]["표본과 원문 같음"], 1)

    def test_deterministic(self):
        a, _ = sl.select(self.rows, {"S1"}, n=8, seed=7)
        b, _ = sl.select(list(reversed(self.rows)), {"S1"}, n=8, seed=7)
        self.assertEqual([c["notice_id"] for c in a], [c["notice_id"] for c in b])


if __name__ == "__main__":
    unittest.main()
