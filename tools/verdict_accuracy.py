#!/usr/bin/env python3
"""자격 판정 정확도(KPI N-02) — 정답셋 기반, 조건 추출과 판정기를 이어서 잰다(2026-12-01 강사 피드백 "판정기 통합 + 정답셋 평가 우선").

정답 판정: 개발용 조건 정답 v1.1 final30(사람 검수 조건 116개·논리 트리)을 판정기(`graphrag.evaluator.evaluate_notice`)에 넣어 나온 판정.
  판정기가 정답 트리를 손실 없이 판정하는지는 `tools/verify_logic_integrity.py` L5로 따로 확인했다(39/39).
  검수 발췌가 공고 요건 전체라고 보고(text_requirements=reviewed) 확정 판정(가능·불가)을 허용한다.
  사람이 직접 매긴 판정 정답이 아니다. 파일럿 사람 판정(라벨 B 30건)은 공고 10개 중 4개가 엔진에 없고 6개는 본문 요건이 추출되지 않아
  비교할 수 없다(`tools/graphrag/pilot_verdict_eval.py`).

비교하는 판정(모두 같은 공고의 구조화 필드 조건은 함께 쓴다)
  structured_only        구조화 필드만. 서비스 안전장치(REQ_UNPARSED)대로 본문 요건이 없으면 '가능'을 내지 않는다 = 지금 서비스(검수 전 공고)
  structured_only_g1_hard 같은 것인데 G-1(검수 전 K-Startup 업력 soft)을 끈 경우 — G-1 손익 비교
  structured_only_g1_soft 같은 것인데 G-1을 전부 soft로 둔 경우(12-01 첫 결정). 기본은 조건부 soft(본문 업력 문구가 선택지와 어긋날 때만)
  structured_unguarded   구조화 필드만인데 안전장치를 끈 가정(본문 요건을 무시하고 확정한다면) — 안전장치가 막는 위험의 크기
  auto_before            자동 추출 후보(규칙+LLM, 검수 큐 파일 = 12-01 수정 전 규칙)를 검수 없이 조건으로 쓴 경우(논리는 AND 가정)
  auto_after             같은 방식, 지금 규칙 코드(12-01 필드 경계·지역 목록·되풀이 제거 수정 후)

프로필: 판정기가 읽는 값(사업장 지역·업력·예비창업 여부·대표 나이·중소기업 여부, G-2 기업 형태·인증·근로자·매출)을 격자로 만든
720개(지역 8 × 업력 5 × 나이 3 × 중소기업(확인서·예정·모름) 3 × G-2 입력(신청 대상 포함) 2).
12-01 첫 측정은 중소기업 2·G-2 없이 240개였고, 확인서 보유·신청 대상 입력이 없어 정답 '가능'이 나올 수 없었다.
--extra 이름=예측.jsonl[,논리.jsonl] 로 다른 추출 결과(예: tools/llm_extraction_ab.py 예측)를 같은 방식(검수 없이 AND 가정)으로 더한다.
지표: 정확도(공고 단위 부트스트랩 95% 구간 accuracy_ci)·κ, 혼동행렬, 위험 지표
  unsafe_eligible      정답 '불가'인데 '가능'(잘못된 신청 유도, 가장 나쁨)
  overclaim_eligible   정답이 '가능'이 아닌데 '가능'(정답은 확인 필요인 요건이 남아 있는데 가능이라 함)
  missed_exclusion     정답 '불가'인데 '불가'가 아님(걸러야 할 공고를 못 거름)
  false_exclusion      정답이 '불가'가 아닌데 '불가'(기회를 빼앗음)

  python tools/verdict_accuracy.py --out data/eval/verdict_accuracy_20261201.json
"""
from __future__ import annotations

import argparse
import copy
import itertools
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import gold_bridge
from graphrag.engine import TODAY, Engine
import dataclasses

from graphrag.evaluator import DEFAULT_OPTIONS, ELIGIBLE, NEEDS_CHECK, NOT_ELIGIBLE, Profile, evaluate_notice
from graphrag.label_eval import resolve_region

VERDICTS = [ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK]
REGIONS = ["서울 성동구", "부산 해운대구", "대구 중구", "경남 진주시", "경기 수원시", "강원 춘천시", "울산 남구", "인천 남동구"]
AGES = [0, 1, 3, 6, 9]  # 0 = 예비창업자
FOUNDER = [29, 38, 52]
SME = ["certified", "expected", None]
# G-2(사용자 결정 2026-12-01, 팀 검토 전): 기업 형태·인증·근로자·매출을 모르는 경우와 입력한 경우(일반 중소기업 예시)
G2 = [None, {"business_types": [], "certifications": ["벤처기업"], "employees": 8, "revenue_krw": 5e8, "applicant_type": ["일반기업"]}]


def profiles() -> list[tuple[str, Profile]]:
    out = []
    for reg, age, fa, sme, g2 in itertools.product(REGIONS, AGES, FOUNDER, SME, G2):
        rid = resolve_region(reg)[0]
        out.append((f"{reg}|{age}|{fa}|{sme}|{'g2' if g2 else '-'}", Profile(region=rid, business_age_years=None if age == 0 else age,
                                                                             pre_founder=age == 0, founder_age=fa, sme_status=sme, **(g2 or {}))))
    return out


def preds_as_requirements(nid: str, preds: list[dict], roots: list[dict] | None = None) -> list[dict]:
    """자동 추출 예측 → 판정기 요건(검수 없이 그대로 믿는다고 가정). 논리 트리(roots)가 없으면 AND 가정."""
    conds = []
    for p in preds:
        g = {"gold_condition_id": p["condition_id"], "review_status": "VERIFIED", "condition_type": p["condition_type"],
             "field": p["field"], "operator": p["operator"], "value": p["value"], "unit": p.get("unit"), "raw_text": p.get("raw_text") or "",
             "source_field": (p.get("source") or {}).get("source_field")}
        c = gold_bridge.to_condition(g, nid, resolve_region)
        if c:
            conds.append(c)
    if not conds:
        return []
    if roots:  # 예측 논리 트리(온톨로지 추출). 옮기지 않은 조건(우대 등)을 가리키는 잎은 뺀다
        known = {c["cond_id"] for c in conds}

        def keep(n):
            if n["node_type"] == "CONDITION_REF":
                return n if n["condition_id"] in known else None
            kids = [k for k in (keep(ch) for ch in n["children"]) if k]
            return {**n, "children": kids} if kids else None
        kids = [k for k in (keep(r) for r in roots) if k]
        used = {x for k in kids for x in _leaves(k)}
        kids += [{"node_type": "CONDITION_REF", "condition_id": c["cond_id"]} for c in conds if c["cond_id"] not in used]
        tree = {"node_type": "LOGICAL_GROUP", "group_id": f"{nid}#P", "operator": "AND", "children": kids}
        return [{"req_id": f"{nid}#P1", "logic_tree": tree, "logic_basis": "predicted", "conditions": conds}]
    tree = {"node_type": "LOGICAL_GROUP", "group_id": f"{nid}#A", "operator": "AND",
            "children": [{"node_type": "CONDITION_REF", "condition_id": c["cond_id"]} for c in conds]}
    return [{"req_id": f"{nid}#A1", "logic_tree": tree, "logic_basis": "assumed", "conditions": conds}]


def _leaves(n: dict) -> list[str]:
    return [n["condition_id"]] if n["node_type"] == "CONDITION_REF" else [x for c in n["children"] for x in _leaves(c)]


def variant(base: dict, reqs: list[dict] | None, text_req: str) -> dict:
    n = copy.copy(base)
    n["gold_requirements"] = reqs or []
    n["text_requirements"] = text_req
    n.pop("review_stale", None)
    return n


def kappa(pairs: list[tuple[str, str]]) -> float | None:
    n = len(pairs)
    if not n:
        return None
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in VERDICTS) / (n * n)
    return None if pe == 1 else round((po - pe) / (1 - pe), 4)


def score(pairs: list[tuple[str, str]], clusters: list[tuple[int, int]] | None = None) -> dict:
    """clusters = 공고별 (맞은 수, 판정 수). 주면 공고 단위 부트스트랩 95% 정확도 구간(`tools/eval_stats.py`)을 더한다.
    같은 공고의 프로필 720개 판정은 서로 묶여 있어 판정 단위(Wilson) 구간은 너무 좁다(참고로만 같이 낸다)."""
    conf = {h: {s: sum(1 for a, b in pairs if a == h and b == s) for s in VERDICTS} for h in VERDICTS}
    n = len(pairs)
    ref_ne = sum(conf[NOT_ELIGIBLE].values())
    return {"judgments": n, "accuracy": round(sum(a == b for a, b in pairs) / n, 4), "kappa": kappa(pairs),
            "system_distribution": dict(Counter(b for _, b in pairs)),
            "unsafe_eligible": conf[NOT_ELIGIBLE][ELIGIBLE], "overclaim_eligible": conf[NOT_ELIGIBLE][ELIGIBLE] + conf[NEEDS_CHECK][ELIGIBLE], "missed_exclusion": ref_ne - conf[NOT_ELIGIBLE][NOT_ELIGIBLE],
            "exclusion_recall": round(conf[NOT_ELIGIBLE][NOT_ELIGIBLE] / ref_ne, 4) if ref_ne else None,
            "false_exclusion": conf[ELIGIBLE][NOT_ELIGIBLE] + conf[NEEDS_CHECK][NOT_ELIGIBLE],
            "confusion_reference_to_system": conf,
            **({"accuracy_ci": _accuracy_ci(clusters)} if clusters else {})}


def _accuracy_ci(clusters: list[tuple[int, int]]) -> dict:
    import eval_stats as es

    r = es.bootstrap_accuracy_ci(clusters)
    return {"low": r["accuracy"]["low"], "high": r["accuracy"]["high"], "se": r["accuracy"]["se"], "unit": "notice",
            "clusters": r["clusters"], "reps": r["reps"], "seed": r["seed"], "wilson_iid": r["wilson_iid"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--extra", nargs="*", default=[], help="이름=예측.jsonl (평가기 예측 모양)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import condition_error_analysis as cea
    import evaluate_condition_pipeline_v11 as ev

    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    gold_rows = ev.read_jsonl(ROOT / cfg["gold_dir"] / "reviewed_condition_gold.jsonl")
    auto = {"auto_before": cea.predictions(gold_rows, fresh_rules=False), "auto_after": cea.predictions(gold_rows, fresh_rules=True)}
    logic: dict[str, dict[str, list]] = {}
    for spec in a.extra:
        name, paths = spec.split("=", 1)
        path, _, lpath = paths.partition(",")
        auto[name] = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
        if lpath:
            logic[name] = {r["notice_id"]: r["logical_roots"] for r in map(json.loads, Path(lpath).read_text(encoding="utf-8").splitlines()) if r}
    gold = gold_bridge.load()
    engine = Engine()
    gold_bridge.detach(engine.notices)  # 서비스 그래프에 붙은 검수 요건을 떼고 '검수 전' 공고로 시작한다
    by_id = {n["notice_id"]: n for n in engine.notices}
    today = date.fromisoformat(TODAY)
    profs = profiles()
    systems = ["structured_only", "structured_only_g1_hard", "structured_only_g1_soft", "structured_unguarded", *auto]
    opts = {"structured_only_g1_hard": dataclasses.replace(DEFAULT_OPTIONS, g1_kstartup_age_unreviewed="hard"),
            "structured_only_g1_soft": dataclasses.replace(DEFAULT_OPTIONS, g1_kstartup_age_unreviewed="soft")}
    pairs: dict[str, list[tuple[str, str]]] = {s: [] for s in systems}
    per_notice, missing = {}, []
    clusters: dict[str, list[tuple[int, int]]] = {s: [] for s in systems}
    for nid, g in sorted(gold.items()):
        base = by_id.get(nid)
        if base is None:
            missing.append(nid)
            continue
        raw = base.get("text_requirements", "unparsed")
        notices = {
            "reference": variant(base, g["requirements"], "reviewed"),
            "structured_only": variant(base, None, raw),
            "structured_only_g1_hard": variant(base, None, raw),
            "structured_only_g1_soft": variant(base, None, raw),
            "structured_unguarded": variant(base, None, "reviewed"),
            **{k: variant(base, preds_as_requirements(nid, [p for p in v if p["notice_id"] == nid], logic.get(k, {}).get(nid)), "reviewed")
               for k, v in auto.items()},
        }
        row = {s: Counter() for s in systems}
        ref_dist = Counter()
        for _, prof in profs:
            ref = evaluate_notice(notices["reference"], prof, engine.rg, today=today)["verdict"]
            ref_dist[ref] += 1
            for s in systems:
                got = evaluate_notice(notices[s], prof, engine.rg, opts.get(s, DEFAULT_OPTIONS), today=today)["verdict"]
                pairs[s].append((ref, got))
                row[s]["agree" if got == ref else "disagree"] += 1
        per_notice[nid] = {"reference": dict(ref_dist), **{s: round(row[s]["agree"] / len(profs), 3) for s in systems}}
        for s in systems:
            clusters[s].append((row[s]["agree"], len(profs)))
    ref_all = Counter(a for a, _ in pairs[systems[0]])
    conds = [c for g in gold.values() for r in g["requirements"] for c in r["conditions"]]
    support = Counter(c["attribute"] if not c["value"].get("unsupported") else "unsupported" for c in conds)
    blocked = sum(1 for g in gold.values() if any(c["value"].get("unsupported") for r in g["requirements"] for c in r["conditions"]))
    out = {"measured_at": date.today().isoformat(), "rule_today": TODAY, "status": "사용자 결정(2026-12-01, 팀 검토 전)",
           "reference": "개발용 조건 정답 v1.1 final30 → 판정기(사람 판정 정답 아님)", "profiles": len(profs),
           "notices": len(per_notice), "notices_missing_in_engine": missing, "reference_distribution": dict(ref_all),
           "gold_conditions_judgeable": {"total": len(conds), "by_attribute": dict(support.most_common()),
                                         "notices_with_unjudgeable_condition": blocked},
           "systems": {s: score(pairs[s], clusters[s]) for s in systems}, "per_notice_accuracy": per_notice}
    for s in systems:
        m = out["systems"][s]
        ci = m.get("accuracy_ci") or {}
        print(f"{s:22s} acc {m['accuracy']:.3f} [{ci.get('low')}, {ci.get('high')}] κ {m['kappa']}  unsafe {m['unsafe_eligible']} overclaim {m['overclaim_eligible']}  excl_recall {m['exclusion_recall']}  "
              f"false_excl {m['false_exclusion']}  dist {m['system_distribution']}")
    print("reference", dict(ref_all), out["gold_conditions_judgeable"])
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
