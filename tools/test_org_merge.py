"""기관 병합 목록·반영 도구 시험(tools/org_merge_list.py, tools/org_merge_apply.py). DB 없이 돈다.

실행: python tools/test_org_merge.py
"""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from org_merge_apply import MOVE, RELS, apply_group, check_group, read_groups  # noqa: E402
from org_merge_list import merge_groups  # noqa: E402

HEAD = ["묶음", "비교키", "역할", "org_id", "표기", "공고기관_연결", "수행기관_연결", "검수(O/X)", "메모"]


def write_csv(rows):
    f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8-sig", newline="")
    w = csv.writer(f)
    w.writerow(HEAD)
    w.writerows(rows)
    f.close()
    return Path(f.name)


class MergeListTests(unittest.TestCase):
    def test_groups_by_key_and_keeps_most_linked(self):
        rows = [{"id": "A", "name": "씨엔티테크(주)", "announced": 19, "executed": 0},
                {"id": "B", "name": "씨엔티테크", "announced": 5, "executed": 2},
                {"id": "C", "name": "한국창업진흥원", "announced": 9, "executed": 0},
                {"id": "D", "name": "크립톤 부산센터", "announced": 1, "executed": 0},
                {"id": "E", "name": "크립톤", "announced": 1, "executed": 0}]
        g = merge_groups(rows)
        self.assertEqual(len(g), 1)  # 한 노드뿐인 기관, 크립톤·크립톤 부산센터는 묶지 않는다
        self.assertEqual((g[0]["keep"]["id"], [m["id"] for m in g[0]["merge"]]), ("A", ["B"]))


class ReadGroupsTests(unittest.TestCase):
    def test_only_o_groups_and_aliases(self):
        p = write_csv([["1", "k", "남김", "ORG:a", "(주)리벤처스", 4, 0, "O(초안)", ""],
                       ["1", "k", "합침", "ORG:b", "리벤처스", 1, 0, "", ""],
                       ["1", "k", "합침", "ORG:c", "주식회사 리벤처스", 1, 0, "", ""],
                       ["2", "k2", "남김", "ORG:d", "부산테크노파크", 14, 0, "X", "다른 기관"],
                       ["2", "k2", "합침", "ORG:e", "(주)부산테크노파크", 1, 0, "", ""],
                       ["3", "k3", "남김", "ORG:f", "온랩", 1, 0, "", ""],
                       ["3", "k3", "합침", "ORG:g", "주식회사 온랩", 1, 0, "", ""]])
        groups, errors = read_groups(p)
        self.assertEqual(errors, [])
        self.assertEqual([g["no"] for g in groups], ["1"])  # X·빈칸은 뺀다
        self.assertEqual(groups[0]["aliases"], ["리벤처스", "주식회사 리벤처스"])

    def test_errors(self):
        p = write_csv([["1", "k", "남김", "ORG:a", "x", 1, 0, "O", ""],
                       ["1", "k", "남김", "ORG:b", "y", 1, 0, "O", ""],
                       ["2", "k2", "남김", "ORG:c", "z", 1, 0, "O", ""]])
        _, errors = read_groups(p)
        self.assertTrue(any("남김이 둘" in e for e in errors))
        self.assertTrue(any("묶음 2" in e for e in errors))


class CheckAndApplyTests(unittest.TestCase):
    G = {"no": "1", "keep": {"id": "K", "name": "씨엔티테크(주)"}, "merge": [{"id": "M", "name": "씨엔티테크"}], "aliases": ["씨엔티테크"]}

    def nodes(self, **over):
        rel = {"type": "ANNOUNCED_BY", "incoming": True, "other": "N1", "props": {}}
        n = {"K": {"id": "K", "name": "씨엔티테크(주)", "rels": []}, "M": {"id": "M", "name": "씨엔티테크", "rels": [rel]}}
        n.update(over)
        return n

    def test_check(self):
        self.assertIsNone(check_group(self.G, self.nodes()))
        self.assertIn("없음", check_group(self.G, self.nodes(M={"id": "M", "name": None, "rels": []})))
        self.assertIn("이름이 다름", check_group(self.G, self.nodes(K={"id": "K", "name": "다른 이름", "rels": []})))
        odd = {"id": "M", "name": "씨엔티테크", "rels": [{"type": "SAME_AS", "incoming": False, "other": "x", "props": {}}]}
        self.assertIn("다른 관계", check_group(self.G, self.nodes(M=odd)))

    def test_apply_moves_both_rel_types_then_deletes_then_sets_aliases(self):
        class Tx:
            def __init__(self):
                self.calls = []

            def run(self, q, **p):
                self.calls.append((q, p))
                tx = self

                class R:
                    def single(self):
                        return {"moved": 2, "deleted": 1}

                    def consume(self):
                        return None
                _ = tx
                return R()

        tx = Tx()
        out = apply_group(tx, self.G)
        self.assertEqual(out, {"moved": 4, "deleted": 1})
        qs = [q for q, _ in tx.calls]
        self.assertEqual(qs[:2], [MOVE[t] for t in RELS])
        self.assertIn("DELETE old", qs[2])
        self.assertNotIn("DETACH", qs[2])  # 관계가 남아 있으면 실패해야 한다
        self.assertEqual(tx.calls[3][1], {"keep": "K", "aliases": ["씨엔티테크"]})


if __name__ == "__main__":
    unittest.main()
