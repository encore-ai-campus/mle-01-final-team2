#!/usr/bin/env python3
"""개체(지역) 정규화 정확도와 업력·나이 선택값 해석을 손으로 확인한 사례로 잰다(읽기 전용).

지역: tests/fixtures/region_normalization_cases.json의 표기마다 실제 해석기 세 개를 돌린다.
- label_eval.resolve_region: 판정·정답 변환에 쓰는 해석기('경북 구미시'처럼 상위 지역이 앞에 오면 그 안에서 좁힌다)
- RegionGraph.resolve_abbr: K-Startup 지역 약칭 사전만 본다
- RegionGraph.find_by_name: 이름이 정확히 같은 개념(하나면 확정, 여럿이면 모호)
지표(해석기마다):
- precision = 맞힌 코드 / 코드를 낸 수(모호·미해소여야 할 사례에서 코드를 내면 틀린 것으로 센다)
- recall = 맞힌 코드 / 코드가 정해져야 하는 사례 수
- ambiguity_abstain = 모호해야 할 사례에서 코드를 내지 않은 비율(동명 시군구를 확정하지 않는지)
- unresolved_abstain = 옮길 수 없어야 할 사례(폐지·상위 불일치·사전에 없음)에서 코드를 내지 않은 비율
지역 사전 전체에서 이름 하나가 코드 여럿에 대응하는 경우(동명 지역)도 센다(정확히 같은 이름, 행정 접미사를 뗀 이름).

업력·나이: tests/fixtures/value_parsing_cases.json의 K-Startup 선택값을 normalize_values의 해석 함수에 넣어 기대 경계와 비교한다.

사용: python tools/eval_region_normalization.py [--out 결과.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))  # normalize_values가 graphrag를 최상위 이름으로 읽는다

from tools.graphrag import label_eval  # noqa: E402

REGION_CASES = ROOT / "tests" / "fixtures" / "region_normalization_cases.json"
VALUE_CASES = ROOT / "tests" / "fixtures" / "value_parsing_cases.json"
SUFFIX_RE = re.compile("(" + "|".join(label_eval.SUFFIX) + ")$")


def _resolvers(g) -> dict:
    def by_name(s: str) -> tuple[str | None, bool]:
        ids = g.find_by_name(s.strip())
        return (ids[0], False) if len(ids) == 1 else (None, bool(ids))
    return {"label_eval.resolve_region": label_eval.resolve_region,
            "RegionGraph.resolve_abbr": lambda s: (g.resolve_abbr(s), False),
            "RegionGraph.find_by_name": by_name}


def score(cases: list[dict], fn) -> dict:
    tp = predicted = need_code = amb_total = amb_abstain = unr_total = unr_abstain = 0
    rows = []
    for c in cases:
        code, flag = fn(c["surface"])
        ok = False
        if code:
            predicted += 1
        if c["expected"] == "code":
            need_code += 1
            ok = code == c["code"]
            tp += ok
        elif c["expected"] == "ambiguous":
            amb_total += 1
            ok = code is None
            amb_abstain += ok
        else:
            unr_total += 1
            ok = code is None
            unr_abstain += ok
        rows.append({"surface": c["surface"], "kind": c["kind"], "expected": c.get("code") or c["expected"], "got": code, "flag": flag, "ok": ok})
    rate = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
    return {"cases": len(cases), "predicted_codes": predicted, "correct_codes": tp,
            "precision": rate(tp, predicted), "recall": rate(tp, need_code),
            "ambiguity_abstain": rate(amb_abstain, amb_total), "unresolved_abstain": rate(unr_abstain, unr_total),
            "wrong": [r for r in rows if not r["ok"]], "by_kind": _by_kind(rows)}


def _by_kind(rows: list[dict]) -> dict:
    out: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        out[r["kind"]][0] += r["ok"]
        out[r["kind"]][1] += 1
    return {k: f"{a}/{b}" for k, (a, b) in sorted(out.items())}


def ambiguity_census(g) -> dict:
    """지역 사전(폐지 제외, 묶음 포함)에서 이름 하나가 코드 여럿에 대응하는 경우."""
    exact, stripped = defaultdict(list), defaultdict(list)
    for rid, n in g.nodes.items():
        name = n.get("name")
        if not name:
            continue
        exact[name].append(rid)
        base = SUFFIX_RE.sub("", name)
        if n.get("level") in ("SIGUNGU", "GU") and len(base) >= 2:
            stripped[base].append(rid)
    multi = {k: sorted(v) for k, v in exact.items() if len(v) > 1}
    multi_stripped = {k: sorted(set(v)) for k, v in stripped.items() if len(set(v)) > 1}
    levels = Counter(g.nodes[r]["level"] for v in multi.values() for r in v)
    return {"names_total": len(exact), "nodes_total": len(g.nodes),
            "ambiguous_names": len(multi), "nodes_under_ambiguous_names": sum(len(v) for v in multi.values()),
            "ambiguous_name_share": round(len(multi) / len(exact), 4), "levels_of_ambiguous_nodes": dict(levels),
            "top": sorted(((k, len(v)) for k, v in multi.items()), key=lambda x: (-x[1], x[0]))[:15],
            "ambiguous_names_list": sorted(multi),
            "ambiguous_after_suffix_strip": len(multi_stripped),
            "ambiguous_after_suffix_strip_only": sorted(k for k in multi_stripped if k not in multi and not any(k + s in multi for s in ("시", "군", "구"))),
            # 접미사를 떼면 시도 약칭과 같아지는 시군구('광주시' -> '광주'): 표기만으로 시군구인지 시도(묶음)인지 갈린다
            "sigungu_base_equals_abbreviation": sorted(f"{n['name']}({rid})" for rid, n in g.nodes.items() if n.get("level") in ("SIGUNGU", "GU")
                                                      and SUFFIX_RE.sub("", n["name"]) in {**g.sido_abbr, **g.legacy_abbr})}


def evaluate_regions(path: Path = REGION_CASES) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    g = label_eval.rg()
    cases = data["cases"]
    return {"fixture": path.relative_to(ROOT).as_posix(), "cases": len(cases), "expected_kinds": dict(Counter(c["expected"] for c in cases)),
            "resolvers": {name: score(cases, fn) for name, fn in _resolvers(g).items()},
            "abbr_only": score([c for c in cases if c["kind"] in ("abbr", "legacy_abbr")], _resolvers(g)["RegionGraph.resolve_abbr"]),
            "census": ambiguity_census(g)}


def evaluate_values(path: Path = VALUE_CASES) -> dict:
    from normalize_values import business_age_structured, founder_age_structured
    data = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for key, fn in (("business_age", business_age_structured), ("founder_age", founder_age_structured)):
        wrong = []
        for c in data[key]:
            got = fn(c["surface"])
            want = c["expected"]
            ok = got is None if want is None else (got is not None and all(got.get(k) == v for k, v in want.items()))
            if not ok:
                wrong.append({"surface": c["surface"], "expected": want, "got": got})
        n = len(data[key])
        out[key] = {"cases": n, "correct": n - len(wrong), "accuracy": round((n - len(wrong)) / n, 4), "wrong": wrong}
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", help="결과 JSON 경로(선택)")
    ap.add_argument("--cases", type=Path, default=REGION_CASES, help="지역 사례 파일(기본: region_normalization_cases.json, 모호·예외: region_ambiguity_cases_v2.json)")
    a = ap.parse_args()
    rep = {"region": evaluate_regions(a.cases.resolve()), "values": evaluate_values()}
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
