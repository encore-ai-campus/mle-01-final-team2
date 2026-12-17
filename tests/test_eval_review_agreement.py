"""tools/eval_review_agreement.py의 일치도 계산을 손계산 예제로 확인한다."""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import eval_review_agreement as ra


def test_cohen_kappa_hand_computed():
    # 10건: A/B 둘 다 Y 4, 둘 다 N 3, A=Y·B=N 2, A=N·B=Y 1
    a = ["Y"] * 4 + ["N"] * 3 + ["Y"] * 2 + ["N"]
    b = ["Y"] * 4 + ["N"] * 3 + ["N"] * 2 + ["Y"]
    # po = 7/10, A: Y6 N4, B: Y5 N5 -> pe = .6*.5 + .4*.5 = .5
    # kappa = (.7-.5)/(1-.5) = 0.4
    assert ra.percent_agreement(a, b) == 0.7
    assert math.isclose(ra.cohen_kappa(a, b), 0.4)


def test_cohen_kappa_perfect_and_degenerate():
    assert ra.cohen_kappa(["X", "Y"], ["X", "Y"]) == 1.0
    assert ra.cohen_kappa(["X", "X"], ["X", "X"]) == 1.0
    # 한쪽이 한 클래스만 쓰면 pe = po 이므로 kappa = 0
    assert ra.cohen_kappa(["X", "X", "X", "Y"], ["X", "X", "X", "X"]) == 0.0


def test_fleiss_kappa_hand_computed():
    # 3명, 4건. 사례별 P_i: [1, 1/3, 1/3, 1]
    rows = [["Y", "Y", "Y"], ["Y", "Y", "N"], ["N", "N", "Y"], ["N", "N", "N"]]
    # p_bar = (1 + 1/3 + 1/3 + 1)/4 = 2/3, p_Y = p_N = 6/12 -> pe = .5
    # kappa = (2/3 - .5)/(.5) = 1/3
    assert math.isclose(ra.fleiss_kappa(rows), 1 / 3)


def test_specific_agreement_and_confusion():
    a = ["Y", "Y", "N", "N"]
    b = ["Y", "N", "N", "N"]
    sa = ra.specific_agreement(a, b, ["Y", "N"])
    assert sa == {"Y": round(2 / 3, 4), "N": 0.8}
    assert ra.confusion(a, b, ["Y", "N"]) == {"Y": {"Y": 1, "N": 1}, "N": {"Y": 0, "N": 2}}


def test_bootstrap_ci_is_deterministic():
    a = ["Y", "N"] * 10
    b = ["Y", "N"] * 9 + ["N", "Y"]
    stat = lambda ix: ra.cohen_kappa([a[i] for i in ix], [b[i] for i in ix])
    one = ra.bootstrap_ci(stat, len(a), reps=200, seed=7)
    two = ra.bootstrap_ci(stat, len(a), reps=200, seed=7)
    assert one == two
    assert one["low"] <= ra.cohen_kappa(a, b) <= one["high"]


def test_analyze_end_to_end(tmp_path: Path):
    cols = ["대상 ID", "공고", "공고명", "검수 종류", "결과 출처", "조정 사유", "C 최종 상태",
            "A 판단", "B 판단", "A 프로필 기대 판정", "B 프로필 기대 판정", "C 최종 프로필 기대 판정",
            *[c for cs in ra.NOTE_COLUMNS.values() for c in cs]]
    data = [
        ("N1-P1", "ELIGIBLE", "ELIGIBLE", ""),
        ("N1-P2", "NEEDS_CHECK", "NOT_ELIGIBLE", "NOT_ELIGIBLE"),
        ("N2-P1", "NOT_ELIGIBLE", "NOT_ELIGIBLE", ""),
    ]
    path = tmp_path / "m.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for cid, a, b, c in data:
            row = {k: "" for k in cols}
            row.update({"대상 ID": cid, "공고": cid[:2], "검수 종류": ra.PROFILE_KIND,
                        "A 프로필 기대 판정": a, "B 프로필 기대 판정": b, "C 최종 프로필 기대 판정": c})
            w.writerow(row)
    frozen = tmp_path / "f.jsonl"
    frozen.write_text("\n".join(json.dumps({"case_id": c, "reference_verdict": v}) for c, v in
                                [("N1-P1", "ELIGIBLE"), ("N1-P2", "NOT_ELIGIBLE")]), encoding="utf-8")
    out = tmp_path / "o.json"
    assert ra.main(["--csv", str(path), "--frozen", str(frozen), "--out", str(out), "--reps", "50"]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["all_profile_rows"]["A_vs_B"]["n"] == 3
    assert res["frozen_subset"]["A_vs_B"]["n"] == 2
    assert res["frozen_subset"]["B_vs_reference"]["percent_agreement"] == 1.0
    assert [c["case_id"] for c in res["disagreement_cases"]] == ["N1-P2"]


def test_pass_rates():
    def row(kind, a="", b="", c="", status="", pa="", pb="", pc=""):
        return {"검수 종류": kind, "A 판단": a, "B 판단": b, "C 최종 판단": c, "취합 상태": status,
                "A 프로필 기대 판정": pa, "B 프로필 기대 판정": pb, "C 최종 프로필 기대 판정": pc}
    rows = [row("대표 원자 조건", "APPROVE", "APPROVE"),                       # A·B 합의 승인
            row("대표 원자 조건", "APPROVE", "CORRECTION_REQUESTED", "CORRECTION_REQUESTED"),
            row("공고 종합 검수", "APPROVE"),                                    # 단독 승인
            row("대표 복합 논리", "NEEDS_CONFIRMATION", "APPROVE", "HOLD", "BLOCKED"),
            row(ra.PROFILE_KIND, pa="ELIGIBLE", pb="ELIGIBLE"),
            row(ra.PROFILE_KIND, pa="ELIGIBLE", pb="NOT_ELIGIBLE", pc="NOT_ELIGIBLE"),
            row(ra.PROFILE_KIND, pa="ELIGIBLE", pb="NEEDS_CHECK"),
            row(ra.PROFILE_KIND, pa="ELIGIBLE", pb="ELIGIBLE", pc="ELIGIBLE", status="BLOCKED")]
    pr = ra.pass_rates(rows)
    allc = pr["condition"]["전체"]
    assert (allc["rows"], allc["pass_strict"], allc["pass_rate_strict"], allc["pass_rate_with_single"]) == (4, 1, 0.25, 0.5)
    assert pr["condition"]["공고 종합 검수"]["final"] == {"단독:APPROVE": 1}
    assert pr["first_pass_approve"]["A"] == {"judged": 4, "approve": 3, "rate": 0.75}
    assert pr["profile"] == {"rows": 4, "label_settled": 2, "rate": 0.5, "blocked": 1}
