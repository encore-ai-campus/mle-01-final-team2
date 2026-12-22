"""추가 라벨링 공고 고르기와 초안 채우기(재현율 계획 6번). 사람이 라벨을 다는 일은 하지 않는다.

- 후보: `data/condition_inputs/v1/20261125/extraction_inputs.jsonl`(5,116건)
- 뺄 것: 대표 표본 100건(개발 80·평가 20)과 원문이 같은 공고(같은 글이 다른 ID로 있는 경우), 너무 짧은 글(기본 40자 미만),
  조건 표시말(이상·이하·이내·소재·대상·제외 등)이 하나도 없는 글
- 층: 출처(BIZINFO·KSTARTUP) × 글 길이 3구간. 층마다 고르게, 순서는 시드로 고정한 해시 순(결정적)
- 초안: 개발 80건과 같은 경로(기존 규칙 추출기 `extract_condition_candidates.extract_one` → 실험 E → R1~R10)의 후보를 `prefill`로 붙인다. **검토 전 힌트**이며 정답이 아니다
- 출력(`data/goldsets/conditions/expansion_v1/`): selection.json(고른 이유·층·제외 수), prefill.jsonl(공고마다 원문·후보),
  review_sheet.csv(후보 한 줄씩, 사람이 채울 빈 칸 포함)

- 2차(expansion_v2, 사용자 결정 2026-11-30, 팀 검토 전): `--priority qual`이면 층 안에서 규칙이 못 잡는 필드
  (정성 요건·신청자 유형·인증·참여 이력·재무·사업자 등록·채용)의 표시말이 많은 공고를 먼저 고른다. 같은 점수면 해시 순.
  `--exclude-from`으로 앞선 선정(prefill.jsonl)의 공고·같은 원문을 뺀다. `--max-chars`로 너무 긴 글을 뺀다

사용: python tools/select_label_expansion.py [--n 24] [--seed 20261129] [--min-chars 40]
     python tools/select_label_expansion.py --n 100 --priority qual --exclude-from data/goldsets/conditions/expansion_v1/prefill.jsonl \
         --max-chars 1200 --out data/goldsets/conditions/expansion_v2
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_rules_v3 as r3  # noqa: E402
import extract_condition_candidates as ec  # noqa: E402

v2 = r3.v2
OUT = ROOT / "data" / "goldsets" / "conditions" / "expansion_v1"
MARKERS = re.compile(r"이상|이하|이내|미만|초과|소재|대상|제외|불가|해당|기업|창업|업력|만\s*\d+\s*세")
SOURCES = ("BIZINFO", "KSTARTUP")
# 규칙 v1~v5가 거의 못 잡는 필드의 표시말(정답·은 라벨 v1의 근거 문구에서 뽑음). 공고마다 서로 다른 표시말 수가 점수다
QUAL_CUES = {
    "QUALITATIVE_QUALIFICATION": r"보유|가능한|의지|의향|관심|실적|정상\s*영업|영업\s*중|휴\s*[·ㆍ]?\s*폐업|체납|4대\s*보험|컨소시엄|소속",
    "APPLICANT_TYPE": r"대학생|대학원생|중장년|청년|기관|단체|법인|개인|팀|투자사|사업주|연구소",
    "CERTIFICATION": r"인증|인정서|면허|허가|지정",
    "PARTICIPATION_HISTORY": r"입주\s*경험|중복\s*(입주|지원|참여|수혜)|선정된\s*적|수혜|참여\s*이력|기\s*참여",
    "FINANCIAL_STATUS": r"투자를?\s*유치|신용\s*평가|신용등급|부채|자본\s*잠식|보증",
    "BUSINESS_REGISTRATION": r"사업자\s*등록|과세\s*사업자",
    "HIRE_STATUS": r"채용|고용\s*유지|정규직",
}
_CUES = {f: re.compile(p) for f, p in QUAL_CUES.items()}


def qual_score(text: str) -> int:
    """규칙이 못 잡는 필드 표시말이 나온 필드 수 + 표시말 종류 수(같은 필드 안 중복은 한 번)."""
    hits = {f: {m.group(0) for m in rx.finditer(text)} for f, rx in _CUES.items()}
    return sum(1 for v in hits.values() if v) * 10 + sum(len(v) for v in hits.values())


def _key(seed: int, nid: str) -> str:
    return hashlib.sha256(f"{seed}:{nid}".encode()).hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def select(rows: list[dict], excluded_ids: set[str], n: int, seed: int, min_chars: int = 40,
           priority: str = "none", max_chars: int | None = None, prior_ids: set[str] | None = None) -> tuple[list[dict], dict]:
    prior_ids = prior_ids or set()
    excluded_texts = {_norm(r["raw_text"]) for r in rows if r["notice_id"] in excluded_ids}
    prior_texts = {_norm(r["raw_text"]) for r in rows if r["notice_id"] in prior_ids}
    why = Counter()
    pool, seen = [], set()
    for r in sorted(rows, key=lambda r: _key(seed, r["notice_id"])):
        t = _norm(r["raw_text"])
        if r["notice_id"] in excluded_ids:
            why["대표 표본 100건"] += 1
        elif t in excluded_texts:
            why["표본과 원문 같음"] += 1
        elif r["notice_id"] in prior_ids or t in prior_texts:
            why["앞선 추가 라벨과 같음"] += 1
        elif t in seen:
            why["고른 공고와 원문 같음"] += 1
        elif len(r["raw_text"]) < min_chars:
            why[f"{min_chars}자 미만"] += 1
        elif not MARKERS.search(r["raw_text"]):
            why["조건 표시말 없음"] += 1
        elif max_chars and len(r["raw_text"]) > max_chars:
            why[f"{max_chars}자 초과"] += 1
        else:
            seen.add(t)
            pool.append(r)
    lengths = sorted(len(r["raw_text"]) for r in pool)
    cuts = (lengths[len(lengths) // 3], lengths[2 * len(lengths) // 3]) if lengths else (0, 0)

    def band(r: dict) -> str:
        n_ = len(r["raw_text"])
        return "short" if n_ < cuts[0] else "mid" if n_ < cuts[1] else "long"

    strata: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in pool:
        strata[(r["source_system"], band(r))].append(r)
    if priority == "qual":  # 층 안에서 점수 높은 순, 같으면 해시 순(위 정렬이 유지된다)
        for k in strata:
            strata[k].sort(key=lambda r: -qual_score(r["raw_text"]))
    keys = [(s, b) for s in SOURCES for b in ("short", "mid", "long")]
    chosen, i = [], 0
    while len(chosen) < n and any(strata[k] for k in keys):
        k = keys[i % len(keys)]
        if strata[k]:
            r = strata[k].pop(0)
            chosen.append({**r, "_stratum": f"{k[0]}/{k[1]}"})
        i += 1
    meta = {"pool_after_exclusion": len(pool), "excluded": dict(why), "length_cuts_chars": list(cuts),
            "strata": dict(Counter(c["_stratum"] for c in chosen)), "priority": priority, "max_chars": max_chars}
    if priority == "qual":
        meta["qual_score"] = {"chosen_mean": round(sum(qual_score(c["raw_text"]) for c in chosen) / max(len(chosen), 1), 2),
                              "pool_mean": round(sum(qual_score(r["raw_text"]) for r in pool) / max(len(pool), 1), 2),
                              "cues": QUAL_CUES}
    return chosen, meta


def prefill(row: dict) -> list[dict]:
    """개발 80건과 같은 경로: 기존 규칙 추출기(extract_one) 후보 → 실험 E → R1~R10."""
    clean = {k: v for k, v in row.items() if not k.startswith("_")}
    clean.setdefault("evidence", [])
    return r3.extract(clean, ec.extract_one(clean), r3.ALL_RULES)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=24)
    ap.add_argument("--seed", type=int, default=20261129)
    ap.add_argument("--min-chars", type=int, default=40)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--priority", default="none", choices=("none", "qual"))
    ap.add_argument("--max-chars", type=int)
    ap.add_argument("--exclude-from", type=Path, action="append", default=[], help="앞선 선정의 prefill.jsonl(여러 번 가능)")
    a = ap.parse_args(argv)
    rows = v2.load_jsonl(v2.INPUTS)
    excluded = {r["notice_id"] for r in v2.load_jsonl(v2.SAMPLES)}
    prior = {r["notice_id"] for p in a.exclude_from for r in v2.load_jsonl(p)}
    chosen, meta = select(rows, excluded, a.n, a.seed, a.min_chars, a.priority, a.max_chars, prior)
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    packets = []
    for r in chosen:
        cands = prefill(r)
        packets.append({"notice_id": r["notice_id"], "source_system": r["source_system"], "title": r.get("title"),
                        "stratum": r["_stratum"], "source_field": "raw_text", "source_text": r["raw_text"],
                        "review_status": "UNREVIEWED", "prefill_source": "rules_v3(E+R1~R10)",
                        "prefill": [{k: c.get(k) for k in ("condition_type", "category_id", "field", "operator", "value", "unit", "raw_text")}
                                    | {"start_char": c["source"]["location"]["start_char"], "end_char": c["source"]["location"]["end_char"]}
                                    for c in cands]})
    (out / "prefill.jsonl").write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in packets), encoding="utf-8", newline="\n")
    with (out / "review_sheet.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["notice_id", "stratum", "no", "field", "operator", "value", "unit", "raw_text", "start_char", "end_char",
                    "판정(맞음/고침/삭제)", "고친 값", "빠진 조건(새 줄로)", "메모"])
        for p in packets:
            if not p["prefill"]:
                w.writerow([p["notice_id"], p["stratum"], 0, "", "", "", "", "(초안 없음)", "", "", "", "", "", ""])
            for i, c in enumerate(p["prefill"], 1):
                w.writerow([p["notice_id"], p["stratum"], i, c["field"], c["operator"], json.dumps(c["value"], ensure_ascii=False),
                            c["unit"] or "", c["raw_text"], c["start_char"], c["end_char"], "", "", "", ""])
    sel = {"created_at": date.today().isoformat(),
           "status": ("사용자 결정(2026-11-30, 팀 검토 전). 은 라벨 2차(규칙이 못 잡는 필드 우선)" if a.priority == "qual"
                      else "사용자 결정(2026-11-29, 팀 검토 전). 라벨은 사람이 단다"),
           "exclude_from": [x.resolve().relative_to(ROOT).as_posix() for x in a.exclude_from],
           "seed": a.seed, "n": len(chosen), "min_chars": a.min_chars, "input": v2.INPUTS.relative_to(ROOT).as_posix(),
           "excluded_ids_from": v2.SAMPLES.relative_to(ROOT).as_posix(), **meta,
           "prefill_candidates": sum(len(p["prefill"]) for p in packets),
           "notices": [{"notice_id": p["notice_id"], "stratum": p["stratum"], "chars": len(p["source_text"]),
                        "prefill": len(p["prefill"])} for p in packets],
           "guide": "docs/condition/PROPOSAL_조건정답_표기관례_필드목록_v0.1.md §6"}
    (out / "selection.json").write_text(json.dumps(sel, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: sel[k] for k in ("n", "pool_after_exclusion", "excluded", "strata", "prefill_candidates")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
