"""SFT 합성 변형: 학습용 정답(train 24) 공고의 숫자·지역만 바꿔 새 예시를 만든다. 라벨도 같이 바뀌므로 정확하다.

- 결정: 사용자 결정(2026-11-30, 팀 검토 전). **학습에만** 쓴다. 시험 6·평가 20·교차 검증 겹에는 넣지 않는다
- 바꾸는 것(공고마다 변형 하나, 시드로 고정):
    NUM  업력·나이(YEAR)·인원(PERSON)·비율(PERCENT) 조건의 숫자. 근거 문구 안의 그 숫자만 바꾸고 값도 같이 바꾼다
    REG  시도 하나(EQ)인 소재지·주소 조건의 지역 이름. 원문에서 그 표기(정식/줄임)를 모두 같은 쪽 표기로 바꾼다.
         도는 도로, 시는 시로만 바꾼다. 나이는 "청년"이 있으면 청년 범위 안, 하나짜리 나이는 원래 값 ±10 안에서만 고른다
- 다른 조건은 글자만 따라 옮긴다(근거 문구가 바뀐 원문에서 같은 순서로 다시 찾아져야 한다. 못 찾으면 그 변형은 버린다)
- 금액(KRW)·범위가 아닌 문자열 값·여러 지역 목록은 바꾸지 않는다(틀리게 바꿀 위험이 크다)

사용: python tools/sft_synthetic_variants.py [--out data/sft/conditions_v2/synthetic_v1.jsonl] [--seed 20261130]
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_sft_dataset as b  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402

OUT = ROOT / "data/sft/conditions_v2/synthetic_v1.jsonl"
SIDO = [("서울특별시", "서울"), ("부산광역시", "부산"), ("대구광역시", "대구"), ("인천광역시", "인천"), ("광주광역시", "광주"),
        ("대전광역시", "대전"), ("울산광역시", "울산"), ("세종특별자치시", "세종"), ("경기도", "경기"), ("강원특별자치도", "강원"),
        ("충청북도", "충북"), ("충청남도", "충남"), ("전북특별자치도", "전북"), ("전라남도", "전남"), ("경상북도", "경북"),
        ("경상남도", "경남"), ("제주특별자치도", "제주")]
CHOICES = {("BUSINESS_AGE", "YEAR"): [1, 2, 3, 5, 7, 10], ("APPLICANT_AGE", "YEAR"): [19, 20, 29, 34, 39, 40, 45, 50, 60],
           ("EMPLOYEE_COUNT", "PERSON"): [3, 5, 10, 20, 50], ("REVENUE", "PERCENT"): [5, 10, 20, 30, 50]}
AGE_RANGES = [(19, 34), (19, 39), (20, 45), (40, 64), (50, 69)]
YOUTH_RANGES = [(15, 34), (19, 34), (19, 39)]  # "청년"이 있으면 청년 나이 안에서만
NEAR = {"APPLICANT_AGE": 10}  # 나이 하나짜리는 원래 값 ±10 안에서만(중장년·청년 같은 말과 어긋나지 않게)


def _rank(seed: int, *key) -> str:
    return hashlib.sha256(":".join(map(str, (seed, *key))).encode()).hexdigest()


def _occurrence(text: str, quote: str, start: int) -> int:
    n, at = 0, text.find(quote)
    while 0 <= at < start:
        n, at = n + 1, text.find(quote, at + 1)
    return n


def _find(text: str, quote: str, occ: int) -> int:
    at = -1
    for _ in range(occ + 1):
        at = text.find(quote, at + 1)
        if at < 0:
            return -1
    return at


def _relocate(row: dict, new_text: str, new_quotes: dict[int, str]) -> dict | None:
    """조건마다 근거 문구를 바뀐 원문에서 같은 순서로 다시 찾는다. 하나라도 못 찾으면 None."""
    out = copy.deepcopy(row)
    out["source_text"] = new_text
    for i, c in enumerate(out["gold_conditions"]):
        ref = c.get("evidence_reference") or {}
        if ref.get("start_char") is None:
            return None
        old_q = row["source_text"][ref["start_char"]:ref["end_char"]]
        q = new_quotes.get(i, old_q)
        at = _find(new_text, q, _occurrence(row["source_text"], old_q, ref["start_char"]))
        if at < 0:
            return None
        c["raw_text"] = q
        c["evidence_reference"] = {**ref, "start_char": at, "end_char": at + len(q)}
    return out


def num_variant(row: dict, seed: int) -> tuple[dict, dict] | None:
    conds = row["gold_conditions"]
    order = sorted(range(len(conds)), key=lambda i: _rank(seed, row["notice_id"], "num", i))
    for i in order:
        c = conds[i]
        key = (c.get("field"), c.get("unit"))
        ref = c.get("evidence_reference") or {}
        if key not in CHOICES or ref.get("start_char") is None:
            continue
        s, e = ref["start_char"], ref["end_char"]
        quote = row["source_text"][s:e]
        if c.get("operator") == "BETWEEN" and key == ("APPLICANT_AGE", "YEAR"):
            lo, hi = c["value"]["lower"]["value"], c["value"]["upper"]["value"]
            nums = [m for m in re.finditer(r"\d+", quote)]
            if [int(m.group()) for m in nums] != [lo, hi]:
                continue
            pool = YOUTH_RANGES if "청년" in row["source_text"] else AGE_RANGES
            pick = sorted((r for r in pool if r != (lo, hi)), key=lambda r: _rank(seed, row["notice_id"], r))[0]
            new_q = quote[:nums[0].start()] + str(pick[0]) + quote[nums[0].end():nums[1].start()] + str(pick[1]) + quote[nums[1].end():]
            value = {"lower": {**c["value"]["lower"], "value": pick[0]}, "upper": {**c["value"]["upper"], "value": pick[1]}}
            change = {"field": c["field"], "from": [lo, hi], "to": list(pick)}
        elif isinstance(c.get("value"), int) and not isinstance(c.get("value"), bool):
            hits = [m for m in re.finditer(r"\d+", quote) if int(m.group()) == c["value"]]
            if len(hits) != 1 or len(re.findall(r"\d+", quote)) != 1:
                continue
            near = NEAR.get(c["field"])
            opts = [x for x in CHOICES[key] if x != c["value"] and (near is None or abs(x - c["value"]) <= near)]
            if not opts:
                continue
            new_v = sorted(opts, key=lambda x: _rank(seed, row["notice_id"], i, x))[0]
            m = hits[0]
            new_q = quote[:m.start()] + str(new_v) + quote[m.end():]
            value, change = new_v, {"field": c["field"], "from": c["value"], "to": new_v}
        else:
            continue
        new_text = row["source_text"][:s] + new_q + row["source_text"][e:]
        out = _relocate(row, new_text, {i: new_q})
        if out is None:
            continue
        out["gold_conditions"][i]["value"] = value
        return out, {"kind": "NUM", **change}
    return None


def reg_variant(row: dict, seed: int) -> tuple[dict, dict] | None:
    names = {full: short for full, short in SIDO}
    for i, c in enumerate(row["gold_conditions"]):
        if c.get("field") not in ("BUSINESS_LOCATION", "APPLICANT_ADDRESS") or c.get("operator") != "EQ" or c.get("value") not in names:
            continue
        full, short = c["value"], names[c["value"]]
        ref = c.get("evidence_reference") or {}
        quote = row["source_text"][ref.get("start_char", 0):ref.get("end_char", 0)]
        surface = full if full in quote else short if short in quote else None
        if surface is None:
            continue
        same_kind = [x for x in SIDO if x[0] != full and x[0][-1] == full[-1]]  # 도는 도로, 시는 시로("도내" 같은 말과 맞게)
        if not same_kind:
            continue
        new_full, new_short = sorted(same_kind, key=lambda x: _rank(seed, row["notice_id"], x[0]))[0]
        new_surface = new_full if surface == full else new_short
        if (surface == short and full in row["source_text"]) or any(other in row["source_text"] for other in (new_full, new_short)):
            continue  # 바꿀 지역이 원문에 이미 있으면 헷갈리니 건너뛴다
        new_text = row["source_text"].replace(surface, new_surface)
        quotes = {}
        for j, cj in enumerate(row["gold_conditions"]):
            rj = cj.get("evidence_reference") or {}
            if rj.get("start_char") is not None:
                q = row["source_text"][rj["start_char"]:rj["end_char"]]
                if surface in q:
                    quotes[j] = q.replace(surface, new_surface)
        out = _relocate(row, new_text, quotes)
        if out is None:
            continue
        for cj in out["gold_conditions"]:  # 값에 같은 지역이 들어 있으면 같이 바꾼다
            if cj.get("value") == full:
                cj["value"] = new_full
            elif isinstance(cj.get("value"), list):
                cj["value"] = [new_full if x == full else x for x in cj["value"]]
        return out, {"kind": "REG", "field": c["field"], "from": full, "to": new_full, "surface": [surface, new_surface]}
    return None


def build(seed: int = 20261130) -> tuple[list[dict], dict]:
    gold, _ = v12.load_gold()
    train = v12.split_ids("train24", gold)
    rows, skipped = [], []
    for r in sorted(gold, key=lambda x: x["notice_id"]):
        if r["notice_id"] not in train:
            continue
        base = {**r, "gold_conditions": r.get("gold_conditions", []) + r.get("missed_condition_candidates", [])}
        got = num_variant(base, seed) or reg_variant(base, seed)
        if got is None:
            skipped.append(r["notice_id"])
            continue
        new, change = got
        ex = b.example(new)
        ex["metadata"] |= {"notice_id": f"{r['notice_id']}#syn1", "label_source": "SYNTHETIC_FROM_GOLD",
                           "synthetic_of": r["notice_id"], "transform": change}
        rows.append(ex)
    return rows, {"seed": seed, "from": "gold v1.2 train24", "made": len(rows), "skipped_no_transform": len(skipped),
                  "kinds": {k: sum(x["metadata"]["transform"]["kind"] == k for x in rows) for k in ("NUM", "REG")}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--seed", type=int, default=20261130)
    a = ap.parse_args(argv)
    rows, info = build(a.seed)
    a.out.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in rows), encoding="utf-8", newline="\n")
    print(json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
