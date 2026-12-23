"""사람이 하는 시험의 도구: 빈 검수표, 시간 절감 기록, 설명 일관성 채점."""
import tempfile
import unittest
from pathlib import Path

from tools import eval_consistency as ec
from tools import review_packet as rp
from tools import time_study as ts


def notices(n: int = 30) -> list[dict]:
    return [{"notice_id": f"BIZINFO:PBLN_{900000 + i:015d}", "title": f"[부산] 공고 {i}", "detail_url": "https://example.com", "source_text": "=부산 소재 중소기업 " * 20}
            for i in range(n)]


class ReviewPacketTests(unittest.TestCase):
    def test_blank_and_no_seen_notice(self):
        rows = [*notices(), {**notices(1)[0], "notice_id": "KSTARTUP:177844"}]
        self.assertNotIn("KSTARTUP:177844", {r["notice_id"] for r in rp.pick(rows, 30, 1)})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.xlsx"
            items = rp.cases(rows)
            rp.write(path, items)
            got = rp.read(path)
            self.assertEqual(len(got), 40)
            self.assertEqual(set(got.values()), {""})  # 판정 칸은 비어 있어야 한다
        self.assertGreater(len({i["company"] for i in items}), 4)
        for a, b in zip(items[::2], items[1::2], strict=True):
            self.assertNotEqual(a["company"], b["company"])

    def test_score(self):
        a = {"1": "ELIGIBLE", "2": "NOT_ELIGIBLE", "3": "NEEDS_CHECK"}
        self.assertEqual(rp.score(a, dict(a))["disagreements"], [])
        self.assertEqual(len(rp.score(a, {**a, "3": "ELIGIBLE"})["disagreements"]), 1)
        with self.assertRaises(SystemExit):
            rp.score(a, {**a, "3": ""})


class TimeStudyTests(unittest.TestCase):
    def filled(self, people=4, web=300, ours=150):
        rows = ts.plan(people)
        for r in rows:
            r.update({"걸린 시간(초)": str(ours if r["방법"] == "지원각" else web), "끝냈나(예/아니오)": "예", "정답(예/아니오)": "예"})
        return rows

    def test_balanced(self):
        first = [(r["방법"], r["과제 묶음"]) for r in ts.plan(4) if r["회차"] == 1 and r["과제"] == ts.TASKS[0]]
        self.assertEqual(len(set(first)), 4)  # 방법 둘 × 묶음 둘이 한 번씩 먼저 온다

    def test_score_and_small_sample_note(self):
        res = ts.score(self.filled())
        self.assertEqual(res["전체"]["줄어든 비율 중앙값"], 0.5)
        self.assertIn("주의", res)
        self.assertNotIn("주의", ts.score(self.filled(8)))

    def test_missing_is_refused(self):
        rows = self.filled()
        with self.assertRaises(SystemExit):
            ts.score(rows[1:])
        rows[0]["걸린 시간(초)"] = ""
        with self.assertRaises(SystemExit):
            ts.score(rows)


class ConsistencyTests(unittest.TestCase):
    CASE = {"qid": "q", "stance": True, "facts": [["7년"]]}

    def run_of(self, text, outcome="answered"):
        return {"qid": "q", "kind": "repeat", "i": 0, "answer": text, "outcome": outcome}

    def test_contradiction_and_spacing(self):
        yes, no = self.run_of("7 년 이내면 신청할 수 있습니다 [a#b]"), self.run_of("아니요, 7년을 넘으면 신청할 수 없습니다 [a#b]")
        res = ec.compare(self.CASE, [yes, no])
        self.assertTrue(res["contradiction"])
        self.assertTrue(res["same_facts"])
        self.assertEqual(res["cites"], 1.0)

    def test_held_answer_counts_only_as_outcome(self):
        res = ec.compare(self.CASE, [self.run_of("신청할 수 있습니다 7년"), self.run_of("확인할 수 없습니다", "held")])
        self.assertFalse(res["same_outcome"])
        self.assertFalse(res["contradiction"])
        self.assertIsNone(res["same_facts"])


if __name__ == "__main__":
    unittest.main()
