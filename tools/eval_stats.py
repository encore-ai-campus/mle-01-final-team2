"""평가 점수의 신뢰구간과 짝 비교 검정(수업자료 적용 검토 4위, `docs/reviews/REVIEW_수업자료_적용검토_v0.1.md`).

정답이 30건뿐이라 F1 몇 %p 차이는 공고 몇 개로 뒤집힌다. 점수마다 흔들림의 폭을 같이 낸다.
- 신뢰구간: 공고 단위 군집 부트스트랩(공고를 복원 추출해 micro P/R/F1을 다시 잰다, 기본 2000회·시드 고정, 백분위 95%)
  조건 하나하나는 같은 공고 안에서 서로 묶여 있어서(같은 원문·같은 실수) 조건 단위로 뽑으면 구간이 너무 좁아진다
- 정확도 구간: 군집(공고)별 (맞은 수, 전체 수)를 부트스트랩. 군집이 없으면 Wilson 구간
- 짝 비교: 같은 정답 조건을 두 추출기가 맞혔는지로 McNemar 정확 검정(이항),
  공고별 F1에는 Wilcoxon 부호 순위 정확 검정(0 차이는 뺀다, 동점은 평균 순위)과 짝 부트스트랩(micro F1 차이의 구간)
- 검출 가능 최소 차이(MDD): 짝 차이의 부트스트랩 표준오차로 유의수준 0.05·검정력 0.8에서 가려낼 수 있는 차이와,
  +5%p·+10%p를 가려내려면 정답 공고가 몇 건 필요한지(표준오차가 1/√n로 준다고 가정한 근사)

외부 의존은 numpy만 쓴다(scipy 없음).

사용:
  python tools/eval_stats.py ci <예측.jsonl> [--ids all30|test6|train24]
  python tools/eval_stats.py compare <예측A.jsonl> <예측B.jsonl> [--ids all30] [--out 결과.json]
  python tools/eval_stats.py rules --out data/eval/eval_stats_rules_v3_v4_20261201.json
      규칙 v3·v4를 지금 코드로 다시 만들어(정답은 읽지 않는다) all30·test6·train24 구간과 v3→v4 짝 비교를 낸다
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from statistics import NormalDist
from typing import Iterable, Sequence

import numpy as np

DEFAULT_REPS = 2000
DEFAULT_SEED = 20261201
ALPHA = 0.05
POWER = 0.8


def prf(tp: float, fp: float, fn: float) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def _prf_arrays(s: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """s: (반복, 3) tp·fp·fn 합. 분모 0은 0으로 둔다."""
    tp, fp, fn = s[:, 0], s[:, 1], s[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.where(tp + fp > 0, tp / np.maximum(tp + fp, 1), 0.0)
        r = np.where(tp + fn > 0, tp / np.maximum(tp + fn, 1), 0.0)
        f = np.where(p + r > 0, 2 * p * r / np.where(p + r > 0, p + r, 1), 0.0)
    return p, r, f


def _interval(point: float, draws: np.ndarray, alpha: float = ALPHA) -> dict:
    lo, hi = np.quantile(draws, [alpha / 2, 1 - alpha / 2])
    return {"point": round(float(point), 4), "low": round(float(lo), 4), "high": round(float(hi), 4),
            "se": round(float(np.std(draws, ddof=1)), 4)}


def _indices(n: int, reps: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, n, size=(reps, n))


def bootstrap_prf_ci(counts: Sequence[Sequence[int]], reps: int = DEFAULT_REPS, seed: int = DEFAULT_SEED, alpha: float = ALPHA) -> dict:
    """공고별 (tp, fp, fn) → micro P/R/F1 점추정과 공고 단위 부트스트랩 백분위 구간."""
    c = np.asarray(counts, dtype=float).reshape(-1, 3)
    if len(c) == 0:
        raise ValueError("공고가 없다")
    point = prf(*c.sum(axis=0))
    p, r, f = _prf_arrays(c[_indices(len(c), reps, seed)].sum(axis=1))
    return {"unit": "notice", "clusters": len(c), "reps": reps, "seed": seed, "level": 1 - alpha,
            "precision": _interval(point[0], p, alpha), "recall": _interval(point[1], r, alpha), "f1": _interval(point[2], f, alpha)}


def wilson_ci(k: int, n: int, alpha: float = ALPHA) -> dict:
    if n == 0:
        return {"point": None, "low": None, "high": None}
    z = NormalDist().inv_cdf(1 - alpha / 2)
    ph = k / n
    den = 1 + z * z / n
    mid = (ph + z * z / (2 * n)) / den
    half = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return {"point": round(ph, 4), "low": round(max(0.0, mid - half), 4), "high": round(min(1.0, mid + half), 4)}


def bootstrap_accuracy_ci(clusters: Sequence[Sequence[int]], reps: int = DEFAULT_REPS, seed: int = DEFAULT_SEED, alpha: float = ALPHA) -> dict:
    """군집별 (맞은 수, 전체 수) → 정확도와 군집 부트스트랩 구간. 참고로 군집을 무시한 Wilson 구간도 같이 낸다."""
    c = np.asarray(clusters, dtype=float).reshape(-1, 2)
    if len(c) == 0 or c[:, 1].sum() == 0:
        raise ValueError("판정이 없다")
    s = c[_indices(len(c), reps, seed)].sum(axis=1)
    acc = s[:, 0] / np.maximum(s[:, 1], 1)
    k, n = int(c[:, 0].sum()), int(c[:, 1].sum())
    return {"unit": "cluster", "clusters": len(c), "reps": reps, "seed": seed, "level": 1 - alpha,
            "accuracy": _interval(k / n, acc, alpha), "wilson_iid": wilson_ci(k, n, alpha)}


def mcnemar_exact(b: int, c: int) -> dict:
    """b = A만 맞힘, c = B만 맞힘. 양측 이항 정확 검정(H0: b, c가 반반)."""
    n = b + c
    if n == 0:
        return {"b_only_a": b, "c_only_b": c, "discordant": 0, "p_value": 1.0}
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return {"b_only_a": b, "c_only_b": c, "discordant": n, "p_value": round(min(1.0, 2 * tail), 6)}


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for t in range(i, j + 1):
            ranks[order[t]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def wilcoxon_signed_rank(x: Sequence[float], y: Sequence[float], tol: float = 1e-12) -> dict:
    """짝 (x_i, y_i)의 차이 d = y - x. 0 차이는 버리고(Wilcoxon 방식) 동점은 평균 순위.
    순위 조건부 정확 분포(2배 순위를 정수로 두고 부호 2^n을 동적계획으로 센다)로 양측 p를 낸다."""
    if len(x) != len(y):
        raise ValueError("짝 길이가 다르다")
    d = [b - a for a, b in zip(x, y) if abs(b - a) > tol]
    n = len(d)
    if n == 0:
        return {"n_nonzero": 0, "w_plus": 0.0, "w_minus": 0.0, "p_value": 1.0, "median_diff": 0.0}
    r2 = [int(round(2 * r)) for r in _ranks([abs(v) for v in d])]
    w_plus2 = sum(r for r, v in zip(r2, d) if v > 0)
    total2 = sum(r2)
    dist = np.zeros(total2 + 1, dtype=float)
    dist[0] = 1.0
    for r in r2:
        nxt = dist.copy()
        nxt[r:] += dist[: total2 + 1 - r]
        dist = nxt
    dist /= dist.sum()
    lo, hi = dist[: w_plus2 + 1].sum(), dist[w_plus2:].sum()
    return {"n_nonzero": n, "w_plus": w_plus2 / 2, "w_minus": (total2 - w_plus2) / 2,
            "p_value": round(float(min(1.0, 2 * min(lo, hi))), 6), "median_diff": round(float(np.median(d)), 4)}


def paired_bootstrap(counts_a: Sequence[Sequence[int]], counts_b: Sequence[Sequence[int]], reps: int = DEFAULT_REPS,
                     seed: int = DEFAULT_SEED, alpha: float = ALPHA) -> dict:
    """같은 공고 표본을 두 시스템에 함께 써서 micro F1 차이(B - A)의 구간과 양측 부트스트랩 p를 낸다."""
    a = np.asarray(counts_a, dtype=float).reshape(-1, 3)
    b = np.asarray(counts_b, dtype=float).reshape(-1, 3)
    if a.shape != b.shape:
        raise ValueError("두 시스템의 공고 수가 다르다")
    idx = _indices(len(a), reps, seed)
    fa, fb = _prf_arrays(a[idx].sum(axis=1))[2], _prf_arrays(b[idx].sum(axis=1))[2]
    diff = fb - fa
    point = prf(*b.sum(axis=0))[2] - prf(*a.sum(axis=0))[2]
    p = min(1.0, 2 * min(float(np.mean(diff <= 0)), float(np.mean(diff >= 0))))
    return {"metric": "micro_f1_diff_b_minus_a", "reps": reps, "seed": seed, **_interval(point, diff, alpha), "p_value": round(p, 4)}


def mdd(se: float, alpha: float = ALPHA, power: float = POWER) -> float:
    """양측 alpha, 검정력 power에서 표준오차 se로 가려낼 수 있는 최소 차이(정규 근사)."""
    nd = NormalDist()
    return (nd.inv_cdf(1 - alpha / 2) + nd.inv_cdf(power)) * se


def notices_needed(se: float, n: int, delta: float, alpha: float = ALPHA, power: float = POWER) -> int:
    """지금 n건에서 표준오차 se일 때, 차이 delta를 가려내려면 필요한 공고 수(se ∝ 1/√n 가정)."""
    if delta <= 0:
        raise ValueError("delta > 0")
    return math.ceil(n * (mdd(se, alpha, power) / delta) ** 2)


def power_table(se: float, n: int, deltas: Iterable[float] = (0.05, 0.10)) -> dict:
    return {"se": round(se, 4), "n": n, "alpha": ALPHA, "power": POWER, "mdd": round(mdd(se), 4),
            "notices_needed": {f"+{round(d * 100)}%p": notices_needed(se, n, d) for d in deltas}}


# ---- 조건 추출(정책 1.2.0) 연결 ----

def compare_predictions(preds_a: list[dict], preds_b: list[dict], ids: set[str] | None = None, reps: int = DEFAULT_REPS,
                        seed: int = DEFAULT_SEED) -> dict:
    """두 예측을 같은 정답(v1.2·정책 1.2.0)으로 채점하고 짝 비교한다. B - A 방향."""
    import evaluate_conditions_v12 as v12

    da, db = v12.evaluate_detail(preds_a, ids), v12.evaluate_detail(preds_b, ids)
    na, nb = {n["notice_id"]: n for n in da["notices"]}, {n["notice_id"]: n for n in db["notices"]}
    order = sorted(na)
    ca = [v12.notice_counts(na[k]) for k in order]
    cb = [v12.notice_counts(nb[k]) for k in order]
    ha, hb = v12.gold_hits(da), v12.gold_hits(db)
    keys = sorted(ha)
    b_only = sum(ha[k] and not hb[k] for k in keys)
    c_only = sum(hb[k] and not ha[k] for k in keys)
    f_a = [prf(*c)[2] for c in ca]
    f_b = [prf(*c)[2] for c in cb]
    paired = paired_bootstrap(ca, cb, reps, seed)
    ci_a, ci_b = bootstrap_prf_ci(ca, reps, seed), bootstrap_prf_ci(cb, reps, seed)
    unpaired_se = math.sqrt(ci_a["f1"]["se"] ** 2 + ci_b["f1"]["se"] ** 2)
    return {"notices": len(order), "gold_conditions": len(keys),
            "a": ci_a, "b": ci_b,
            "mcnemar_gold_conditions": {**mcnemar_exact(b_only, c_only), "both_hit": sum(ha[k] and hb[k] for k in keys),
                                        "neither": sum(not ha[k] and not hb[k] for k in keys)},
            "wilcoxon_per_notice_f1": {**wilcoxon_signed_rank(f_a, f_b), "mean_a": round(float(np.mean(f_a)), 4),
                                       "mean_b": round(float(np.mean(f_b)), 4)},
            "paired_bootstrap_micro_f1": paired,
            "power_paired": power_table(paired["se"], len(order)),
            "power_unpaired": power_table(unpaired_se, len(order))}


def rules_report(reps: int = DEFAULT_REPS, seed: int = DEFAULT_SEED) -> dict:
    import condition_rules_v3 as r3
    import condition_rules_v4 as r4
    import evaluate_conditions_v12 as v12

    # v3_raw = 규칙 v3 파일 그대로(C1 관례 맞춤 전). 차이가 공고 여러 곳에 퍼진 짝 비교 예시로 같이 낸다
    v3_raw = r3.generate()[0]
    # v3 = R1~R10 + C1 관례 맞춤(새 규칙 R11~R17 없음). 보고서 3-6 표의 "v3 R1~R10" 행과 같은 예측이다
    v3, v4 = r4.generate(rules=()), r4.generate()
    gold, _ = v12.load_gold()
    out: dict = {"policy_version": v12.POLICY_VERSION, "gold": "conditions v1.2 final30 development", "reps": reps, "seed": seed,
                 "predictions": {"v3_raw": "condition_rules_v3.generate() = R1~R10, C1 전, 지금 코드",
                                 "v3": "condition_rules_v4.generate(rules=()) = R1~R10 + C1, 지금 코드",
                                 "v4": "condition_rules_v4.generate() = R1~R17 + C1, 지금 코드"},
                 "splits": {}}
    for name in ("all30", "test6", "train24"):
        ids = v12.split_ids(name, gold)
        cmp_ = compare_predictions(v3, v4, ids, reps, seed)
        raw = compare_predictions(v3_raw, v4, ids, reps, seed)
        out["splits"][name] = {"v3_raw": raw.pop("a"), "v3": cmp_.pop("a"), "v4": cmp_.pop("b"), "v3_to_v4": cmp_,
                               "v3_raw_to_v4": {k: v for k, v in raw.items() if k != "b"}}
    return out


def _read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import evaluate_conditions_v12 as v12

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c1 = sub.add_parser("ci", help="예측 하나의 micro P/R/F1 신뢰구간")
    c1.add_argument("predictions", type=Path)
    c2 = sub.add_parser("compare", help="두 예측 짝 비교(B - A)")
    c2.add_argument("pred_a", type=Path)
    c2.add_argument("pred_b", type=Path)
    c3 = sub.add_parser("rules", help="규칙 v3·v4 구간과 짝 비교(all30·test6·train24)")
    c3.add_argument("--reps", type=int, default=DEFAULT_REPS)
    c3.add_argument("--seed", type=int, default=DEFAULT_SEED)
    c3.add_argument("--out", type=Path)
    for c in (c1, c2):
        c.add_argument("--ids", default="all30", choices=("all30", "test6", "train24"))
        c.add_argument("--reps", type=int, default=DEFAULT_REPS)
        c.add_argument("--seed", type=int, default=DEFAULT_SEED)
        c.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "rules":
        res = rules_report(a.reps, a.seed)
    elif a.cmd == "ci":
        res = v12.score(_read_jsonl(a.predictions), v12.split_ids(a.ids, v12.load_gold()[0]), ci=True, reps=a.reps, seed=a.seed)
    else:
        ids = v12.split_ids(a.ids, v12.load_gold()[0])
        res = {"ids": a.ids, "a": str(a.pred_a), "b": str(a.pred_b),
               **compare_predictions(_read_jsonl(a.pred_a), _read_jsonl(a.pred_b), ids, a.reps, a.seed)}
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
