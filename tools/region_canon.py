"""평가 때 지역 값을 지역 개념 ID로 맞춘다(결정 시트 1-1 ③, 사용자 결정 2026-12-01·팀 검토 전).

정답과 예측의 지역 값(사업장 소재지·주소·거주지)을 같은 지역 개념 ID로 바꾼 뒤 평가기에 넣는다. 그래서
"강원도"와 "강원특별자치도", "경남"과 "경상남도"처럼 이름만 다른 값은 같은 값으로 본다.
평가기 파일(`evaluate_condition_pipeline_v11.py`)은 고치지 않는다. 메모리 안 사본만 바꾼다.
이름을 하나로 풀 수 없으면(없는 이름, 동명 시군구) 원래 글자를 그대로 둔다.
"""
from __future__ import annotations

import copy
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

REGION_FIELDS = {"BUSINESS_LOCATION", "APPLICANT_ADDRESS", "RESIDENCE"}


@lru_cache(maxsize=4096)
def _canon(name: str) -> str:
    from graphrag.label_eval import resolve_region
    rid, ambiguous = resolve_region(name)
    return rid if rid and not ambiguous else name


def canon_value(v):
    if isinstance(v, str):
        return _canon(v.strip()) if v.strip() else v
    if isinstance(v, list):
        return [canon_value(x) for x in v]
    return v


def canon_gold(rows: list[dict]) -> list[dict]:
    out = copy.deepcopy(rows)
    for r in out:
        for g in r.get("gold_conditions", []) + r.get("missed_condition_candidates", []):
            if g.get("field") in REGION_FIELDS:
                g["value"] = canon_value(g.get("value"))
    return out


def canon_preds(preds: list[dict]) -> list[dict]:
    return [{**p, "value": canon_value(p.get("value"))} if p.get("field") in REGION_FIELDS else p for p in preds]
