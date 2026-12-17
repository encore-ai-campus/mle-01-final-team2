"""골든셋 A/B/C 검수 일치도(Kappa) 계산.

입력: 병합 검수 CSV(core_review_ABC_merged.csv, UTF-8 BOM)와 선택적으로
고정 라벨 JSONL(frozen_profile_labels_47.jsonl).
출력: 일치도 지표와 불일치 사례 목록을 담은 JSON. 검수자 이름 칸은 읽지 않는다.

표준 라이브러리만 사용한다.

    python tools/eval_review_agreement.py --csv <merged.csv> \
        --frozen <frozen_47.jsonl> --out <result.json>
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

VERDICTS = ("ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK")
PROFILE_KIND = "프로필 기대 판정"
CONDITION_KINDS = ("대표 원자 조건", "대표 복합 논리", "공고 종합 검수")
NOTE_COLUMNS = {
    "A": ("A 판단 근거", "A 오류·불확실성 위치", "A 수정 요청"),
    "B": ("B 판단 근거", "B 오류·불확실성 위치", "B 수정 요청", "B 원문 확인 범위·미확보 부분"),
    "C": ("C 조정 근거", "C 최종 수정 내용"),
}


# ---------------------------------------------------------------- 지표
def percent_agreement(a: Sequence[str], b: Sequence[str]) -> float:
    if len(a) != len(b) or not a:
        raise ValueError("두 라벨 목록은 길이가 같고 비어 있지 않아야 한다")
    return sum(x == y for x, y in zip(a, b)) / len(a)


def cohen_kappa(a: Sequence[str], b: Sequence[str], labels: Sequence[str] | None = None) -> float:
    """Cohen's kappa. 기대 일치가 1이면 관측 일치도 1일 때 1.0, 아니면 nan."""
    po = percent_agreement(a, b)
    n = len(a)
    labels = list(labels) if labels else sorted(set(a) | set(b))
    ca, cb = Counter(a), Counter(b)
    pe = sum((ca[k] / n) * (cb[k] / n) for k in labels)
    if math.isclose(pe, 1.0):
        return 1.0 if math.isclose(po, 1.0) else float("nan")
    return (po - pe) / (1 - pe)


def fleiss_kappa(rows: Sequence[Sequence[str]], labels: Sequence[str] | None = None) -> float:
    """rows: 사례마다 평가자 라벨 목록(평가자 수는 모두 같아야 함)."""
    if not rows:
        raise ValueError("빈 입력")
    m = len(rows[0])
    if m < 2 or any(len(r) != m for r in rows):
        raise ValueError("모든 사례의 평가자 수가 같고 2 이상이어야 한다")
    labels = list(labels) if labels else sorted({x for r in rows for x in r})
    n = len(rows)
    counts = [Counter(r) for r in rows]
    p_i = [(sum(c[k] ** 2 for k in labels) - m) / (m * (m - 1)) for c in counts]
    p_bar = sum(p_i) / n
    p_j = [sum(c[k] for c in counts) / (n * m) for k in labels]
    pe = sum(p * p for p in p_j)
    if math.isclose(pe, 1.0):
        return 1.0 if math.isclose(p_bar, 1.0) else float("nan")
    return (p_bar - pe) / (1 - pe)


def confusion(a: Sequence[str], b: Sequence[str], labels: Sequence[str]) -> dict:
    """행=첫 번째 평가자, 열=두 번째 평가자."""
    table = {r: {c: 0 for c in labels} for r in labels}
    for x, y in zip(a, b):
        table[x][y] += 1
    return table


def specific_agreement(a: Sequence[str], b: Sequence[str], labels: Sequence[str]) -> dict:
    """클래스별 일치(positive specific agreement) = 2*n_kk / (행합+열합)."""
    out = {}
    ca, cb = Counter(a), Counter(b)
    for k in labels:
        both = sum(1 for x, y in zip(a, b) if x == y == k)
        denom = ca[k] + cb[k]
        out[k] = None if denom == 0 else round(2 * both / denom, 4)
    return out


def bootstrap_ci(stat: Callable[[list[int]], float], n: int, *, reps: int = 2000,
                 seed: int = 20261216, alpha: float = 0.05) -> dict:
    """사례 단위 복원추출 percentile CI. 정의되지 않는(nan) 반복은 버리고 개수를 남긴다."""
    rng = random.Random(seed)
    vals = []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        v = stat(idx)
        if not math.isnan(v):
            vals.append(v)
    vals.sort()
    if not vals:
        return {"low": None, "high": None, "valid_reps": 0, "reps": reps, "seed": seed}

    def q(p: float) -> float:
        pos = p * (len(vals) - 1)
        lo, hi = math.floor(pos), math.ceil(pos)
        return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)

    return {"low": round(q(alpha / 2), 4), "high": round(q(1 - alpha / 2), 4),
            "valid_reps": len(vals), "reps": reps, "seed": seed}


def pair_report(a: list[str], b: list[str], labels: Sequence[str], *, reps: int, seed: int) -> dict:
    n = len(a)
    return {
        "n": n,
        "percent_agreement": round(percent_agreement(a, b), 4),
        "percent_agreement_ci95": bootstrap_ci(
            lambda ix: percent_agreement([a[i] for i in ix], [b[i] for i in ix]), n, reps=reps, seed=seed),
        "cohen_kappa": round(cohen_kappa(a, b, labels), 4),
        "cohen_kappa_ci95": bootstrap_ci(
            lambda ix: cohen_kappa([a[i] for i in ix], [b[i] for i in ix], labels), n, reps=reps, seed=seed),
        "specific_agreement": specific_agreement(a, b, labels),
        "confusion_rows_first_cols_second": confusion(a, b, labels),
        "marginals": {"first": dict(Counter(a)), "second": dict(Counter(b))},
    }


def fleiss_report(rows: list[list[str]], labels: Sequence[str], *, reps: int, seed: int) -> dict:
    n = len(rows)
    all_agree = sum(len(set(r)) == 1 for r in rows)
    return {
        "n": n,
        "all_raters_agree": all_agree,
        "all_raters_agree_rate": round(all_agree / n, 4),
        "fleiss_kappa": round(fleiss_kappa(rows, labels), 4),
        "fleiss_kappa_ci95": bootstrap_ci(
            lambda ix: fleiss_kappa([rows[i] for i in ix], labels), n, reps=reps, seed=seed),
    }


# ---------------------------------------------------------------- 입력
def load_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_frozen(path: Path | None) -> dict[str, str]:
    if not path:
        return {}
    out = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                out[rec["case_id"]] = rec["reference_verdict"]
    return out


def notes_of(row: dict, who: str) -> dict:
    return {c: row[c].strip() for c in NOTE_COLUMNS[who] if row.get(c, "").strip()}


def condition_binary(value: str) -> str | None:
    """조건 행의 A/B 판단을 승인/비승인 2값으로 접는다(A는 NEEDS_CONFIRMATION, B는 CORRECTION_REQUESTED를 씀)."""
    v = value.strip()
    if not v:
        return None
    return "APPROVE" if v == "APPROVE" else "NOT_APPROVE"


# ---------------------------------------------------------------- 분석
def analyze(rows: list[dict], frozen: dict[str, str], *, reps: int = 2000, seed: int = 20261216) -> dict:
    labels = list(VERDICTS)
    prof = [r for r in rows if r["검수 종류"] == PROFILE_KIND]
    ab = [r for r in prof if r["A 프로필 기대 판정"] and r["B 프로필 기대 판정"]]
    result: dict = {"labels": labels, "bootstrap": {"reps": reps, "seed": seed},
                    "profile_rows": len(prof), "profile_rows_with_A_and_B": len(ab)}

    def subset_report(sub: list[dict]) -> dict:
        a = [r["A 프로필 기대 판정"] for r in sub]
        b = [r["B 프로필 기대 판정"] for r in sub]
        rep = {"A_vs_B": pair_report(a, b, labels, reps=reps, seed=seed),
               "notices": len({r["공고"] for r in sub})}
        # 같은 공고의 프로필 3건은 서로 독립이 아니므로 공고 단위 재표집 CI도 남긴다.
        groups: dict[str, list[int]] = {}
        for i, r in enumerate(sub):
            groups.setdefault(r["공고"], []).append(i)
        keys = sorted(groups)

        def cluster_stat(ix: list[int]) -> float:
            picked = [j for k in ix for j in groups[keys[k]]]
            return cohen_kappa([a[j] for j in picked], [b[j] for j in picked], labels)

        rep["A_vs_B"]["cohen_kappa_cluster_ci95"] = bootstrap_ci(cluster_stat, len(keys), reps=reps, seed=seed)
        with_c = [r for r in sub if r["C 최종 프로필 기대 판정"]]
        if with_c:
            a2 = [r["A 프로필 기대 판정"] for r in with_c]
            b2 = [r["B 프로필 기대 판정"] for r in with_c]
            c2 = [r["C 최종 프로필 기대 판정"] for r in with_c]
            rep["C_labelled_rows"] = len(with_c)
            rep["A_vs_C"] = pair_report(a2, c2, labels, reps=reps, seed=seed)
            rep["B_vs_C"] = pair_report(b2, c2, labels, reps=reps, seed=seed)
            rep["A_vs_B_on_C_rows"] = pair_report(a2, b2, labels, reps=reps, seed=seed)
            rep["fleiss_ABC"] = fleiss_report([list(t) for t in zip(a2, b2, c2)], labels,
                                              reps=reps, seed=seed)
        return rep

    result["all_profile_rows"] = subset_report(ab)

    if frozen:
        sub = [r for r in ab if r["대상 ID"] in frozen]
        missing = sorted(set(frozen) - {r["대상 ID"] for r in sub})
        rep = subset_report(sub)
        ref = [frozen[r["대상 ID"]] for r in sub]
        rep["A_vs_reference"] = pair_report([r["A 프로필 기대 판정"] for r in sub], ref, labels,
                                            reps=reps, seed=seed)
        rep["B_vs_reference"] = pair_report([r["B 프로필 기대 판정"] for r in sub], ref, labels,
                                            reps=reps, seed=seed)
        rep["reference_source"] = dict(Counter(r["결과 출처"] for r in sub))
        rep["reference_distribution"] = dict(Counter(ref))
        rep["missing_in_csv"] = missing
        result["frozen_subset"] = rep

    cases = []
    for r in ab:
        a, b, c = r["A 프로필 기대 판정"], r["B 프로필 기대 판정"], r["C 최종 프로필 기대 판정"]
        if a != b or (c and c != a):
            cases.append({
                "case_id": r["대상 ID"], "notice": r["공고"], "notice_title": r["공고명"],
                "A": a, "B": b, "C": c or None, "reference": frozen.get(r["대상 ID"]),
                "in_frozen": r["대상 ID"] in frozen, "A_B_disagree": a != b,
                "result_source": r["결과 출처"], "c_status": r["C 최종 상태"] or None,
                "adjust_reason": r["조정 사유"].strip() or None,
                "notes": {w: notes_of(r, w) for w in ("A", "B", "C")},
            })
    result["disagreement_cases"] = cases

    cond = {}
    for kind in CONDITION_KINDS:
        sub = [r for r in rows if r["검수 종류"] == kind]
        pairs = [(condition_binary(r["A 판단"]), condition_binary(r["B 판단"])) for r in sub]
        pairs = [p for p in pairs if p[0] and p[1]]
        entry = {"rows": len(sub), "rows_with_A_and_B": len(pairs),
                 "raw_A": dict(Counter(r["A 판단"] or "(빈칸)" for r in sub)),
                 "raw_B": dict(Counter(r["B 판단"] or "(빈칸)" for r in sub))}
        if pairs:
            entry["A_vs_B_binary"] = pair_report([p[0] for p in pairs], [p[1] for p in pairs],
                                                 ["APPROVE", "NOT_APPROVE"], reps=reps, seed=seed)
        cond[kind] = entry
    both = [(condition_binary(r["A 판단"]), condition_binary(r["B 판단"]))
            for r in rows if r["검수 종류"] in CONDITION_KINDS[:2]]
    both = [p for p in both if p[0] and p[1]]
    if both:
        cond["원자+복합 합계"] = {"rows_with_A_and_B": len(both), "A_vs_B_binary": pair_report(
            [p[0] for p in both], [p[1] for p in both], ["APPROVE", "NOT_APPROVE"], reps=reps, seed=seed)}
    result["condition_rows"] = cond
    return result


def condition_final(row: dict) -> str:
    """조건 검수 행의 최종 결과. C가 정했으면 C, 아니면 A·B가 같을 때 그 값, 한 명만 봤으면 '단독:값'."""
    if row.get("C 최종 판단"):
        return row["C 최종 판단"]
    if row.get("취합 상태") == "BLOCKED":
        return "BLOCKED"
    a, b = row.get("A 판단", ""), row.get("B 판단", "")
    if a and b:
        return a if a == b else "DISAGREE"
    return f"단독:{a or b}" if (a or b) else "NONE"


def pass_rates(rows: list[dict]) -> dict:
    """검수 통과율(2026-12-17 강사 피드백). 조건 검수는 최종 APPROVE 비율, 프로필은 최종 라벨이 정해진 비율.
    한 명만 승인한 행(단독)은 엄격 통과율에서 빼고 따로 센다. 첫 검수자별 승인율도 낸다."""
    def rate(k: int, n: int) -> float | None:
        return round(k / n, 4) if n else None
    cond = [r for r in rows if r["검수 종류"] in CONDITION_KINDS]
    out: dict = {"condition": {}, "first_pass_approve": {}}
    for kind in (*CONDITION_KINDS, "전체"):
        sub = cond if kind == "전체" else [r for r in cond if r["검수 종류"] == kind]
        finals = Counter(condition_final(r) for r in sub)
        strict = finals.get("APPROVE", 0)
        single = finals.get("단독:APPROVE", 0)
        out["condition"][kind] = {"rows": len(sub), "final": dict(finals), "pass_strict": strict,
                                  "pass_rate_strict": rate(strict, len(sub)),
                                  "pass_rate_with_single": rate(strict + single, len(sub))}
    for who in ("A", "B"):
        judged = [r[f"{who} 판단"] for r in cond if r.get(f"{who} 판단")]
        out["first_pass_approve"][who] = {"judged": len(judged), "approve": judged.count("APPROVE"),
                                         "rate": rate(judged.count("APPROVE"), len(judged))}
    prof = [r for r in rows if r["검수 종류"] == PROFILE_KIND]
    settled = [r for r in prof if r.get("취합 상태") != "BLOCKED" and (r.get("C 최종 프로필 기대 판정")
               or (r.get("A 프로필 기대 판정") and r.get("A 프로필 기대 판정") == r.get("B 프로필 기대 판정")))]
    out["profile"] = {"rows": len(prof), "label_settled": len(settled), "rate": rate(len(settled), len(prof)),
                      "blocked": sum(r.get("취합 상태") == "BLOCKED" for r in prof)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--csv", required=True, type=Path)
    ap.add_argument("--frozen", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--reps", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=20261216)
    args = ap.parse_args(argv)
    rows = load_rows(args.csv)
    res = analyze(rows, load_frozen(args.frozen), reps=args.reps, seed=args.seed)
    res["pass_rates"] = pass_rates(rows)
    args.out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    fz = res.get("frozen_subset", {}).get("A_vs_B")
    print(json.dumps({"all_A_vs_B_kappa": res["all_profile_rows"]["A_vs_B"]["cohen_kappa"],
                      "frozen_A_vs_B_kappa": fz["cohen_kappa"] if fz else None,
                      "condition_pass_rate_strict": res["pass_rates"]["condition"]["전체"]["pass_rate_strict"],
                      "profile_label_settled_rate": res["pass_rates"]["profile"]["rate"],
                      "out": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
