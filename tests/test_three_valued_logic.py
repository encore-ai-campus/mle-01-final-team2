"""3값 논리(충족 SATISFIED·불충족 UNSATISFIED·모름 UNKNOWN) 검증. 평가기 규칙은 바꾸지 않고 지금 동작을 고정한다.

- evaluate_tree·combine·INVERT(tools/graphrag/evaluator.py)를 Kleene 강한 3값 논리 진리표와 맞춘다.
- 시험 안에 따로 쓴 참조 평가기(불충족 < 모름 < 충족 순서의 min/max)와 무작위 깊은 트리(깊이 4 이상, 같은 조건 반복)를 비교한다.
- 단조성: 모름인 조건 하나를 충족·불충족으로 알게 되어도 이미 확정된 결과(충족↔불충족)는 뒤집히지 않는다.
- NOT은 자식이 하나여야 한다. 평가기는 자식이 여럿이면 첫 자식만 본다(문서화 시험). 정답을 읽는 gold_bridge가 이를 점검한다.
- gold_bridge._prune이 우대(PREFERENCE) 가지를 빼면 OR 요건은 더 엄격해진다(대안이 줄어든다).
데이터 없이 돈다. git에 있는 정답 v1.1을 읽는 시험은 파일이 없으면 건너뛴다.
"""
from __future__ import annotations

import itertools
import json
import random
import tempfile
import unittest
from pathlib import Path

from tools.graphrag import gold_bridge
from tools.graphrag.evaluator import INVERT, SAT, UNK, UNSAT, combine, evaluate_tree

ROOT = Path(__file__).resolve().parents[1]
VALUES = (SAT, UNSAT, UNK)
RANK = {UNSAT: 0, UNK: 1, SAT: 2}  # 참조 평가기: Kleene 강한 논리는 이 순서의 min(AND)·max(OR)·뒤집기(NOT)다
BY_RANK = {v: k for k, v in RANK.items()}


def leaf(cid: str) -> dict:
    return {"node_type": "CONDITION_REF", "condition_id": cid}


def group(op: str, *kids: dict, gid: str | None = None) -> dict:
    return {"node_type": "LOGICAL_GROUP", "group_id": gid or f"G-{op}", "operator": op, "children": list(kids)}


def reference(node: dict, by_id: dict[str, str]) -> str:
    """평가기 코드를 쓰지 않는 참조 구현. 빈 묶음·모르는 연산자·UNRESOLVED는 판정하지 않는다(UNKNOWN)."""
    if node["node_type"] == "CONDITION_REF":
        return by_id.get(node["condition_id"], UNK)
    ranks = [RANK[reference(k, by_id)] for k in node["children"]]
    op = node["operator"]
    if op == "NOT":
        assert len(ranks) == 1, "참조 평가기는 자식 하나인 NOT만 받는다"
        return BY_RANK[2 - ranks[0]]
    if not ranks or op not in ("AND", "OR"):
        return UNK
    return BY_RANK[min(ranks) if op == "AND" else max(ranks)]


def random_tree(rng: random.Random, depth: int, ids: list[str], force_depth: int) -> dict:
    """깊이 force_depth까지는 반드시 묶음을 만들고(깊은 트리 보장), 그 아래는 무작위로 잎·묶음을 고른다."""
    if depth >= force_depth and (depth >= force_depth + 2 or rng.random() < 0.5):
        return leaf(rng.choice(ids))
    op = rng.choice(("AND", "OR", "NOT"))
    if op == "NOT":
        return group(op, random_tree(rng, depth + 1, ids, force_depth))
    n = rng.randint(2, 4)
    kids = [random_tree(rng, depth + 1, ids, force_depth) for _ in range(n)]
    return group(op, *kids)


def depth_of(node: dict) -> int:
    if node["node_type"] == "CONDITION_REF":
        return 0
    return 1 + max(depth_of(k) for k in node["children"])


def refs(node: dict) -> list[str]:
    if node["node_type"] == "CONDITION_REF":
        return [node["condition_id"]]
    return [x for k in node["children"] for x in refs(k)]


class KleeneTruthTableTest(unittest.TestCase):
    """두 값의 AND/OR와 NOT 진리표 전체(3x3, 3)."""

    AND = {(SAT, SAT): SAT, (SAT, UNK): UNK, (SAT, UNSAT): UNSAT,
           (UNK, SAT): UNK, (UNK, UNK): UNK, (UNK, UNSAT): UNSAT,
           (UNSAT, SAT): UNSAT, (UNSAT, UNK): UNSAT, (UNSAT, UNSAT): UNSAT}
    OR = {(SAT, SAT): SAT, (SAT, UNK): SAT, (SAT, UNSAT): SAT,
          (UNK, SAT): SAT, (UNK, UNK): UNK, (UNK, UNSAT): UNK,
          (UNSAT, SAT): SAT, (UNSAT, UNK): UNK, (UNSAT, UNSAT): UNSAT}
    NOT = {SAT: UNSAT, UNSAT: SAT, UNK: UNK}

    def test_and_or_tables_on_combine_and_tree(self):
        for (a, b), want in self.AND.items():
            self.assertEqual(combine("AND", [a, b]), want, (a, b))
            self.assertEqual(evaluate_tree(group("AND", leaf("a"), leaf("b")), {"a": a, "b": b}), want, (a, b))
        for (a, b), want in self.OR.items():
            self.assertEqual(combine("OR", [a, b]), want, (a, b))
            self.assertEqual(evaluate_tree(group("OR", leaf("a"), leaf("b")), {"a": a, "b": b}), want, (a, b))

    def test_not_table(self):
        self.assertEqual(INVERT, self.NOT)
        for a, want in self.NOT.items():
            self.assertEqual(evaluate_tree(group("NOT", leaf("a")), {"a": a}), want)
            self.assertEqual(evaluate_tree(group("NOT", group("NOT", leaf("a"))), {"a": a}), a)  # 이중 부정

    def test_de_morgan_holds_in_three_values(self):
        for a, b in itertools.product(VALUES, repeat=2):
            by_id = {"a": a, "b": b}
            lhs = evaluate_tree(group("NOT", group("AND", leaf("a"), leaf("b"))), by_id)
            rhs = evaluate_tree(group("OR", group("NOT", leaf("a")), group("NOT", leaf("b"))), by_id)
            self.assertEqual(lhs, rhs, (a, b))

    def test_missing_condition_is_unknown(self):
        self.assertEqual(evaluate_tree(leaf("없음"), {}), UNK)
        self.assertEqual(evaluate_tree(group("AND", leaf("a"), leaf("없음")), {"a": SAT}), UNK)
        self.assertEqual(evaluate_tree(group("OR", leaf("a"), leaf("없음")), {"a": SAT}), SAT)


class NaryCombineTest(unittest.TestCase):
    def test_and_or_up_to_five_children_all_combinations(self):
        for n in range(1, 6):
            for vals in itertools.product(VALUES, repeat=n):
                vals = list(vals)
                want_and = UNSAT if UNSAT in vals else (SAT if all(v == SAT for v in vals) else UNK)
                want_or = SAT if SAT in vals else (UNSAT if all(v == UNSAT for v in vals) else UNK)
                self.assertEqual(combine("AND", vals), want_and, vals)
                self.assertEqual(combine("OR", vals), want_or, vals)
                tree_ids = {f"c{i}": v for i, v in enumerate(vals)}
                kids = [leaf(f"c{i}") for i in range(n)]
                self.assertEqual(evaluate_tree(group("AND", *kids), tree_ids), want_and)
                self.assertEqual(evaluate_tree(group("OR", *kids), tree_ids), want_or)

    def test_order_does_not_matter(self):
        for vals in itertools.product(VALUES, repeat=4):
            for perm in itertools.permutations(vals):
                self.assertEqual(combine("AND", list(perm)), combine("AND", list(vals)))
                self.assertEqual(combine("OR", list(perm)), combine("OR", list(vals)))

    def test_empty_children_are_unknown(self):
        # 빈 AND를 충족(항등원)으로 보지 않는다. 조건이 하나도 없는 요건으로 ELIGIBLE을 만들지 않기 위해서다
        for op in ("AND", "OR", "NOT_IN", "XOR", ""):
            self.assertEqual(combine(op, []), UNK)
        self.assertEqual(evaluate_tree(group("AND"), {}), UNK)
        self.assertEqual(evaluate_tree(group("OR"), {}), UNK)

    def test_unknown_operator_is_unknown(self):
        for op in ("XOR", "AT_LEAST", "and", "IMPLIES"):
            for vals in itertools.product(VALUES, repeat=2):
                self.assertEqual(combine(op, list(vals)), UNK, (op, vals))
            self.assertEqual(evaluate_tree(group(op, leaf("a"), leaf("b")), {"a": SAT, "b": SAT}), UNK)

    def test_unresolved_node_is_never_decided(self):
        # 논리를 확정하지 못한 묶음(UNRESOLVED)은 자식이 모두 충족이어도 판정하지 않는다
        for vals in itertools.product(VALUES, repeat=3):
            by_id = {f"c{i}": v for i, v in enumerate(vals)}
            node = group("UNRESOLVED", leaf("c0"), leaf("c1"), leaf("c2"))
            self.assertEqual(evaluate_tree(node, by_id), UNK)
            # UNRESOLVED가 OR의 한 가지이면 다른 가지가 충족일 때만 확정된다
            self.assertEqual(evaluate_tree(group("OR", node, leaf("x")), {**by_id, "x": SAT}), SAT)
            self.assertEqual(evaluate_tree(group("AND", node, leaf("x")), {**by_id, "x": UNSAT}), UNSAT)
            self.assertEqual(evaluate_tree(group("AND", node, leaf("x")), {**by_id, "x": SAT}), UNK)


class NotArityTest(unittest.TestCase):
    """평가기는 NOT의 첫 자식만 본다. 이 동작을 바꾸지 않고 문서로 고정하고, 정답 쪽에서 막는다."""

    def test_not_with_two_children_uses_only_first(self):
        node = group("NOT", leaf("a"), leaf("b"))
        for a, b in itertools.product(VALUES, repeat=2):
            self.assertEqual(evaluate_tree(node, {"a": a, "b": b}), INVERT[a], (a, b))
        # 두 번째 자식이 불충족이어도 결과는 첫 자식만 따른다(소리 없이 무시됨)
        self.assertEqual(evaluate_tree(node, {"a": UNSAT, "b": UNSAT}), SAT)

    def test_not_without_children_raises(self):
        with self.assertRaises(IndexError):
            evaluate_tree(group("NOT"), {})

    def test_gold_bridge_flags_bad_not(self):
        self.assertEqual(gold_bridge.logic_tree_problems(group("NOT", leaf("a"))), [])
        two = gold_bridge.logic_tree_problems(group("AND", leaf("x"), group("NOT", leaf("a"), leaf("b"), gid="N1")))
        self.assertEqual(len(two), 1)
        self.assertIn("NOT 자식 2개", two[0])
        self.assertIn("N1", two[0])
        self.assertIn("NOT 자식 0개", gold_bridge.logic_tree_problems(group("NOT"))[0])
        self.assertIn("모르는 연산자", gold_bridge.logic_tree_problems(group("XOR", leaf("a"), leaf("b")))[0])
        self.assertIn("자식 없는 묶음", gold_bridge.logic_tree_problems(group("AND"))[0])
        self.assertEqual(gold_bridge.logic_tree_problems(group("UNRESOLVED", leaf("a"))), [])


class RandomDeepTreeTest(unittest.TestCase):
    def test_random_trees_match_reference(self):
        rng = random.Random(20261204)
        ids = [f"c{i}" for i in range(6)]  # 잎 수보다 조건이 적어 같은 조건이 여러 번 나온다
        checked = repeated = 0
        for _ in range(400):
            tree = random_tree(rng, 0, ids, force_depth=rng.randint(4, 6))
            self.assertGreaterEqual(depth_of(tree), 4)
            r = refs(tree)
            repeated += len(r) > len(set(r))
            for _ in range(5):
                by_id = {c: rng.choice(VALUES) for c in ids if rng.random() < 0.85}  # 일부 조건은 결과 없음(UNKNOWN)
                self.assertEqual(evaluate_tree(tree, by_id), reference(tree, by_id), json.dumps(tree)[:300])
                checked += 1
        self.assertEqual(checked, 2000)
        self.assertGreater(repeated, 300)  # 반복 잎이 실제로 시험됐는지

    def test_exhaustive_assignments_on_deep_fixed_tree(self):
        # (a AND NOT(b OR (c AND NOT a))) OR (NOT(NOT(d)) AND (b OR c)): 묶음 깊이 6, a·b·c 반복
        tree = group("OR",
                     group("AND", leaf("a"), group("NOT", group("OR", leaf("b"), group("AND", leaf("c"), group("NOT", leaf("a")))))),
                     group("AND", group("NOT", group("NOT", leaf("d"))), group("OR", leaf("b"), leaf("c"))))
        self.assertEqual(depth_of(tree), 6)
        for vals in itertools.product(VALUES, repeat=4):
            by_id = dict(zip("abcd", vals, strict=True))
            self.assertEqual(evaluate_tree(tree, by_id), reference(tree, by_id), by_id)


class MonotonicityTest(unittest.TestCase):
    """정보가 늘어도(모름 -> 충족/불충족) 확정된 결과는 그대로다. 모름은 그 사이 어디로든 갈 수 있다."""

    def assert_monotone(self, tree: dict, by_id: dict[str, str], ids: list[str]) -> int:
        before = evaluate_tree(tree, by_id)
        n = 0
        for c in ids:
            if by_id.get(c, UNK) != UNK:
                continue
            for v in (SAT, UNSAT):
                after = evaluate_tree(tree, {**by_id, c: v})  # 같은 조건의 반복 잎은 모두 같이 바뀐다
                if before != UNK:
                    self.assertEqual(after, before, (json.dumps(tree)[:200], by_id, c, v))
                n += 1
        return n

    def test_refining_unknown_never_flips(self):
        rng = random.Random(4)
        ids = [f"c{i}" for i in range(5)]
        n = 0
        for _ in range(300):
            tree = random_tree(rng, 0, ids, force_depth=4)
            by_id = {c: rng.choice(VALUES) for c in ids}
            n += self.assert_monotone(tree, by_id, ids)
        self.assertGreater(n, 500)

    def test_combine_monotone_exhaustive(self):
        for op in ("AND", "OR"):
            for n in range(1, 5):
                for vals in itertools.product(VALUES, repeat=n):
                    before = combine(op, list(vals))
                    for i, v in enumerate(vals):
                        if v != UNK:
                            continue
                        for new in (SAT, UNSAT):
                            after = combine(op, [*vals[:i], new, *vals[i + 1:]])
                            if before != UNK:
                                self.assertEqual(after, before)


def gold_row(nid: str, conds: list[dict]) -> dict:
    return {"notice_id": nid, "gold_conditions": conds, "missed_condition_candidates": [], "reviewer": "test", "reviewed_at": "2026-12-04",
            "adjudication_status": "REVIEWED_COMPLETE", "source_field": "f", "whole_notice_conditions_complete": True, "source_text": "본문"}


def gold_cond(cid: str, ctype: str = "ELIGIBILITY", field: str = "BUSINESS_AGE", op: str = "LT", value=3) -> dict:
    return {"gold_condition_id": cid, "review_status": "VERIFIED", "condition_type": ctype, "field": field, "category": field,
            "operator": op, "value": value, "unit": "YEAR", "raw_text": cid, "source_field": "f"}


def write_gold(root: Path, nid: str, conds: list[dict], roots: list[dict]) -> None:
    d = root / "development"
    d.mkdir(parents=True)
    (d / "reviewed_condition_gold.jsonl").write_text(json.dumps(gold_row(nid, conds), ensure_ascii=False) + "\n", encoding="utf-8")
    (d / "reviewed_logic_gold.jsonl").write_text(json.dumps({"notice_id": nid, "gold_logic_roots": roots}, ensure_ascii=False) + "\n", encoding="utf-8")


def no_region(_text):
    return None, True


class GoldBridgeValidationTest(unittest.TestCase):
    def test_load_rejects_bad_not_when_strict_and_flags_otherwise(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_gold(root, "SYN:1", [gold_cond("a"), gold_cond("b")], [group("NOT", leaf("a"), leaf("b"), gid="N")])
            with self.assertRaisesRegex(ValueError, "NOT 자식 2개"):
                gold_bridge.load(root, resolve_region=no_region, strict=True)
            out = gold_bridge.load(root, resolve_region=no_region)
            self.assertEqual(len(out["SYN:1"]["review"]["logic_problems"]), 1)

    def test_load_ok_tree_has_no_problem_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_gold(root, "SYN:2", [gold_cond("a"), gold_cond("b")], [group("OR", leaf("a"), leaf("b"))])
            out = gold_bridge.load(root, resolve_region=no_region, strict=True)
            self.assertNotIn("logic_problems", out["SYN:2"]["review"])

    @unittest.skipUnless((gold_bridge.GOLD_ROOT / "development" / "reviewed_logic_gold.jsonl").exists(), "정답 v1.1 없음")
    def test_current_gold_v11_has_no_shape_problem(self):
        out = gold_bridge.load(strict=True)  # 문제가 있으면 ValueError
        self.assertEqual(len(out), 30)
        self.assertFalse(any("logic_problems" in g["review"] for g in out.values()))


class PruneTest(unittest.TestCase):
    """우대·미분류 조건 가지를 뺄 때의 의미 변화. OR에서 빼면 더 엄격해지고 AND에서 빼면 더 느슨해진다."""

    def test_or_branch_pruned_makes_requirement_stricter(self):
        raw = group("OR", leaf("age"), leaf("pref"))
        pruned = gold_bridge._prune(raw, {"age"})
        self.assertEqual(pruned, leaf("age"))  # 자식 하나 남은 OR은 그 자식으로 줄어든다
        by_id = {"age": UNSAT, "pref": SAT}
        self.assertEqual(evaluate_tree(raw, by_id), SAT)
        self.assertEqual(evaluate_tree(pruned, by_id), UNSAT)  # 원래는 우대 가지로 충족되던 것이 불충족이 된다
        for a, p in itertools.product(VALUES, repeat=2):  # 어떤 값에서도 빼고 난 쪽이 더 너그럽지 않다
            self.assertLessEqual(RANK[evaluate_tree(pruned, {"age": a, "pref": p})], RANK[evaluate_tree(raw, {"age": a, "pref": p})])

    def test_or_with_three_keeps_two(self):
        raw = group("OR", leaf("a"), leaf("pref"), leaf("b"))
        self.assertEqual(gold_bridge._prune(raw, {"a", "b"}), group("OR", leaf("a"), leaf("b")))

    def test_and_branch_pruned_makes_requirement_looser(self):
        raw = group("AND", leaf("age"), leaf("pref"))
        pruned = gold_bridge._prune(raw, {"age"})
        for a, p in itertools.product(VALUES, repeat=2):
            self.assertGreaterEqual(RANK[evaluate_tree(pruned, {"age": a, "pref": p})], RANK[evaluate_tree(raw, {"age": a, "pref": p})])

    def test_not_with_pruned_child_disappears(self):
        self.assertIsNone(gold_bridge._prune(group("NOT", leaf("pref")), {"a"}))
        self.assertIsNone(gold_bridge._prune(leaf("pref"), {"a"}))

    def test_load_drops_preference_branch_of_or(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conds = [gold_cond("age"), gold_cond("pref", ctype="PREFERENCE")]
            write_gold(root, "SYN:3", conds, [group("OR", leaf("age"), leaf("pref"), gid="R")])
            req = gold_bridge.load(root, resolve_region=no_region, strict=True)["SYN:3"]["requirements"]
            self.assertEqual(len(req), 1)
            self.assertEqual(req[0]["logic_tree"], leaf("age"))
            self.assertEqual([c["cond_id"] for c in req[0]["conditions"]], ["age"])


class GoldTreeAuditTest(unittest.TestCase):
    def test_audit_counts_on_synthetic_root(self):
        from tools.audit_gold_logic_trees import audit
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_gold(root, "SYN:4", [gold_cond("a"), gold_cond("b"), gold_cond("p", ctype="PREFERENCE")],
                       [group("OR", leaf("a"), leaf("p"), gid="R1"), group("NOT", leaf("a"), leaf("b"), gid="N")])
            rep = audit(root, resolve_region=no_region)
            f = rep["files"]["development/reviewed_logic_gold.jsonl"]
            self.assertEqual(rep["total_violations"], 1)
            self.assertEqual(f["shape"]["not_child_counts"], {"2": 1})
            self.assertEqual(f["prune"]["OR_groups_losing_children"], 1)
            self.assertEqual(f["prune"]["trees_with_pruned_branch"], 1)
            self.assertEqual(f["prune"]["dropped_conditions_by_kind"], {"VERIFIED/PREFERENCE": 1})

    @unittest.skipUnless((ROOT / "data" / "goldsets" / "conditions" / "v1.1").exists(), "정답 폴더 없음")
    def test_current_gold_trees_regression(self):
        # 2026-12-04 측정값: 모양 오류 0건, 정답 v1.1 final30은 OR 가지 빠짐 0건, 우대 단독 요건 3개가 통째로 빠짐(공고 2건)
        from tools.audit_gold_logic_trees import audit
        rep = audit(ROOT / "data" / "goldsets")
        self.assertEqual(rep["total_violations"], 0)
        final30 = rep["files"]["conditions/v1.1/20261126/final30/development/reviewed_logic_gold.jsonl"]
        self.assertEqual(final30["shape"]["trees"], 42)
        self.assertEqual(final30["prune"].get("OR_groups_losing_children", 0), 0)
        self.assertEqual(final30["prune"].get("roots_dropped_whole", 0), 3)
        self.assertEqual(final30["prune"]["notices_affected"], 2)


if __name__ == "__main__":
    unittest.main()
