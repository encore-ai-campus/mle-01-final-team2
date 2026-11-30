#!/usr/bin/env python3
"""SQL 대 온톨로지(그래프) 비교에 정확도 점수를 붙인다: 구성마다 **독립 정답**과 견준 정확도·F1·카파.

왜: 기존 비교(`compare_neo4j.py`)는 기준 C(파이썬 평가기)와 다른 쌍의 수만 셌다. C도 비교 대상 중 하나라 "정답"이 아니다.
강사 피드백(2026-11-30)대로 판정 신뢰성과 온톨로지 적용 실효성을 점수로 보이려면, 어느 구성과도 따로 만든 정답이 필요하다.

독립 정답(코드 규칙): 행정안전부 행정표준코드(10자리)의 앞자리 구조만으로 판정한다. 그래프 간선·지역 사전·평가기를 쓰지 않는다.
  - 공고 지역이 전국 → 충족
  - 프로필 지역 코드가 공고 지역 코드의 접두(끝 0을 뗀 것)로 시작 → 충족(같은 곳이거나 그 안)
  - 공고 지역 코드가 프로필 지역 코드의 접두로 시작하고 더 길다 → 미확인(시도 사용자에게 시군구 공고: 어느 시군구인지 모름)
  - 그 밖 → 불충족. 프로필 지역이 없으면 → 미확인
  - 묶음(경상권 등) 대상은 코드가 없어 정답을 만들 수 없다 → 점수에서 빼고 수를 적는다
  - 전남광주통합특별시(12)처럼 통합된 곳도 현재 코드 체계로 판정한다(옛 코드 공고는 지금 데이터에 없다)

구성(`compare_neo4j.py`와 같다)
  A   SQL 필터(온톨로지 없음: 같은 값일 때만)        A2  SQL + 폐쇄 테이블(온톨로지 계층을 표로)
  A3  SQL 재귀 CTE(온톨로지 계층 간선을 질의 때 따라감)  C   파이썬 평가기(서비스 판정)
  G   Neo4j Cypher(`--neo4j`일 때만. 로컬 Docker 권장, 운영·공용 DB에는 읽기만)

점수(구성마다, 정답 대비): 정확도, 3값 매크로 F1, 값별 정밀도·재현율·F1, 혼동 행렬, 코헨 카파,
  "신청 가능 지역 공고 찾기"(충족 대 나머지) 정밀도·재현율·F1, 계층을 올라가야 충족되는 쌍의 재현율.
  기준 C와의 일치율도 함께 적는다(예전 지표와 이어 보려고).

해석 기준(결과를 보기 전에 정했다, 2026-11-30)
  1. 온톨로지 실효성 = A 대 A2·A3·G의 정답 대비 점수 차이. 차이는 계층(시군구·구 사용자 ↔ 시도 공고)에서만 나야 정상이다
  2. A2·A3·G가 같은 점수면 "계층 판정은 SQL 표로도 같게 풀린다". 그래프 DB만의 정확도 우위는 주장하지 않는다
  3. C가 정답과 다르면 서비스 판정 버그 후보로 예시를 남긴다(정답 규칙의 한계일 수도 있어 사람이 본다)

사용:
    python tools/graphrag/compare_accuracy.py            # A·A2·A3·C → data/eval/compare_accuracy_<날짜>.json
    python tools/graphrag/compare_accuracy.py --neo4j    # G도(NEO4J_* 환경 변수의 서버, 읽기 전용 세션)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import compare_neo4j as cn  # noqa: E402
from graphrag.cleaned import load_cleaned  # noqa: E402
from graphrag.evaluator import SAT, UNK, UNSAT  # noqa: E402
from graphrag.regions import MAX_HOPS, RegionGraph  # noqa: E402

LABELS = (SAT, UNSAT, UNK)
OUT = ROOT / "data" / "eval"


# ----------------------------------------------------------------------------- 독립 정답
def code_prefix(code: str | None) -> str | None:
    """행정표준코드 10자리(시도 2 + 시군구 3 + 읍면동 3 + 리 2)의 자리 구조로 정한 접두.
    시도 5000000000 → '50'(뒤 0을 떼면 '5'가 되어 51·52와 섞이므로 자리로 자른다).
    시군구 끝자리가 0이면(4111000000 수원시) 일반구(41111 장안구 등)를 품으므로 4자리 '4111', 아니면 5자리(41111 → '41111')."""
    if not code or len(code) != 10 or not code.isdigit():
        return None
    if code[2:] == "0" * 8:
        return code[:2]
    if code[5:] == "0" * 5:
        return code[:4] if code[4] == "0" else code[:5]
    return code.rstrip("0")


def truth_status(profile_code: str | None, target: str, target_code: str | None) -> str | None:
    """코드 구조만으로 정한 3값 정답. 정답을 만들 수 없으면(묶음 대상) None."""
    if target == cn.NATIONWIDE:
        return SAT
    t = code_prefix(target_code)
    if t is None:
        return None
    if profile_code is None:
        return UNK
    p = code_prefix(profile_code)
    if p is None:
        return None
    if p.startswith(t):
        return SAT
    if t.startswith(p):
        return UNK
    return UNSAT


# ----------------------------------------------------------------------------- 점수
def scores(truth: list[str], pred: list[str]) -> dict:
    """3값 분류 점수. truth·pred는 같은 순서의 목록."""
    n = len(truth)
    conf = {t: {p: 0 for p in LABELS} for t in LABELS}
    for t, p in zip(truth, pred):
        conf[t][p] += 1
    correct = sum(conf[k][k] for k in LABELS)
    per = {}
    for k in LABELS:
        tp = conf[k][k]
        fp = sum(conf[t][k] for t in LABELS if t != k)
        fn = sum(conf[k][p] for p in LABELS if p != k)
        prec = tp / (tp + fp) if tp + fp else None
        rec = tp / (tp + fn) if tp + fn else None
        f1 = 2 * prec * rec / (prec + rec) if prec and rec else (0.0 if (tp + fp) and (tp + fn) else None)
        per[k] = {"support": tp + fn, "predicted": tp + fp, "precision": _r(prec), "recall": _r(rec), "f1": _r(f1)}
    present = [k for k in LABELS if per[k]["support"]]
    macro = sum(per[k]["f1"] or 0.0 for k in present) / len(present) if present else None
    po = correct / n if n else None
    pe = sum(sum(conf[k].values()) * sum(conf[t][k] for t in LABELS) for k in LABELS) / (n * n) if n else None
    kappa = (po - pe) / (1 - pe) if n and pe is not None and pe < 1 else None
    s = per[SAT]
    return {"n": n, "accuracy": _r(po), "macro_f1": _r(macro), "kappa": _r(kappa), "per_label": per,
            "eligible_region_search": {"precision": s["precision"], "recall": s["recall"], "f1": s["f1"]},
            "confusion_truth_to_pred": conf}


def _r(x):
    return round(x, 4) if isinstance(x, float) else x


# ----------------------------------------------------------------------------- 실행
def run(with_neo4j: bool = False) -> dict:
    hier, notice_region, nodes, edges = cn.load_inputs()
    rg = RegionGraph()
    notice_region, cond_by_notice, dropped = cn.align_with_cleaned(notice_region, load_cleaned(rg))
    universe = sorted(notice_region)
    db = cn.build_sql(hier, notice_region)
    profiles = cn.make_profiles(rg)
    code = {k: v.get("region_code") for k, v in rg.nodes.items()}

    arms = {"A": lambda r: cn.run_sql(db, cn.SQL_A, r), "A2": lambda r: cn.run_sql(db, cn.SQL_A2, r),
            "A3": lambda r: cn.run_sql(db, cn.SQL_A3, r)}
    sess = driver = host = None
    if with_neo4j:
        import sync_graph_neo4j as L
        from neo4j import READ_ACCESS
        driver, dbname, host = L.connect()
        sess = driver.session(database=dbname, default_access_mode=READ_ACCESS)

    names = ["A", "A2", "A3", "C"] + (["G"] if sess else [])
    truth: list[str] = []
    pred = {k: [] for k in names}
    hier_mask: list[bool] = []
    level_of: list[str] = []
    no_truth = Counter()
    c_wrong_examples = []
    for region in profiles:
        res = {}
        for name, f in arms.items():
            rows = f(region)
            sat = {n for n, s in rows if s == "SAT"}
            res[name] = cn.to_status(universe, sat, {n for n, s in rows if s == "UNK"} - sat)
        res["C"] = cn.to_status(universe, *cn.run_c(rg, cond_by_notice, region))
        if sess:
            g_sat, g_unk, _ = cn.run_neo4j(sess, region)
            res["G"] = cn.to_status(universe, g_sat, g_unk)
        anc = rg.ancestors(region) if region else {}
        for n in universe:
            tgt = notice_region[n]
            t = truth_status(code.get(region) if region else None, tgt, code.get(tgt))
            if t is None:
                no_truth[tgt] += 1
                continue
            truth.append(t)
            for k in names:
                pred[k].append(res[k][n])
            hier_mask.append(tgt != cn.NATIONWIDE and 1 <= anc.get(tgt, 99) <= MAX_HOPS)
            level_of.append(rg.nodes[region]["level"] if region else "NONE")
            if res["C"][n] != t and len(c_wrong_examples) < 5:
                c_wrong_examples.append({"profile_region": region, "notice": n, "target": tgt, "truth": t, "C": res["C"][n]})
    if sess:
        sess.close()
        driver.close()

    def sub(mask):
        idx = [i for i, m in enumerate(mask) if m]
        return {k: scores([truth[i] for i in idx], [pred[k][i] for i in idx]) for k in names}

    hier_idx = [i for i, m in enumerate(hier_mask) if m]
    report = {
        "measured_on": time.strftime("%Y-%m-%d"),
        "status": "사용자 결정(2026-11-30, 팀 검토 전). 강사 피드백 '독립 평가와 SQL 비교 실험' 반영",
        "truth": "행정표준코드 접두 규칙(그래프 간선·지역 사전·평가기 미사용)",
        "snapshot": {"notices_with_region_condition_open": len(universe), "profiles": len(profiles), "seed": cn.SEED,
                     "pairs_scored": len(truth), "pairs_without_truth": dict(no_truth), "dropped_not_in_cleaned": len(dropped),
                     "neo4j_host": host},
        "truth_distribution": dict(Counter(truth)),
        "overall": {k: scores(truth, pred[k]) for k in names},
        "hierarchy_pairs_only": {"pairs": len(hier_idx),
                                 "recall_sat": {k: _r(sum(pred[k][i] == SAT for i in hier_idx) / len(hier_idx)) if hier_idx else None for k in names}},
        "by_profile_level": {lv: sub([x == lv for x in level_of]) for lv in sorted(set(level_of))},
        "agreement_with_C": {k: _r(sum(a == b for a, b in zip(pred[k], pred["C"])) / len(truth)) for k in names if k != "C"},
        "C_vs_truth_examples": c_wrong_examples,
    }
    for lv in report["by_profile_level"].values():  # 수준별은 짧게: 정확도·매크로 F1만
        for k in list(lv):
            lv[k] = {"n": lv[k]["n"], "accuracy": lv[k]["accuracy"], "macro_f1": lv[k]["macro_f1"]}
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SQL 대 온톨로지 비교 정확도(독립 정답)")
    ap.add_argument("--neo4j", action="store_true", help="구성 G(Neo4j)도 잰다. NEO4J_* 환경 변수의 서버에 읽기 전용으로 붙는다")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    report = run(a.neo4j)
    path = a.out or OUT / f"compare_accuracy_{time.strftime('%Y%m%d')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: {m: v[m] for m in ("accuracy", "macro_f1", "kappa")} | {"sat_f1": v["eligible_region_search"]["f1"]}
                      for k, v in report["overall"].items()}, ensure_ascii=False, indent=1))
    print("계층 쌍 충족 재현율:", report["hierarchy_pairs_only"])
    print("저장:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
