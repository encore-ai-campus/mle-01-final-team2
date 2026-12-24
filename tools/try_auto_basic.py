"""기업 조건을 넣고 자동 판정을 직접 본다. 이 컴퓨터에 저장된 표만 쓰고 모델·DB를 부르지 않는다.

  python -m tools.try_auto_basic --region "부산 해운대구" --years 3 --employees 4 --type 소상공인 --revenue 2 --sme 있음
  python -m tools.try_auto_basic --region 수원시 --pre        # 예비창업자
"""
from __future__ import annotations

import argparse
import json
import sys

from tools import auto_basic, auto_table
from tools import review_draft as rd
from tools.graphrag.evaluator import Profile
from tools.graphrag.label_eval import rg, resolve_region
from tools.measure_auto_close_votes import M
from tools.requirement_review_queue import source_hash

SETS = ["new30", "fresh30", "fresh30b", "fresh30c", "fresh30d", "fresh30e"]  # 새 공고 180건
TABLES = "table_v2_{}.jsonl"  # 세 번 읽은 표(tools/auto_table.py read)


def load() -> tuple[list[dict], list[dict]]:
    rows = [{**r, "source_hash": source_hash(r["source_text"])} for n in SETS for r in json.loads((M / f"{n}.json").read_text(encoding="utf-8"))]
    return rows, [{r["notice_id"]: r["table"] for r in rd.read_jsonl(M / TABLES.format(k)) if r.get("table")} for k in (1, 2, 3)]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--region", required=True, help="사업장 지역. 예: '부산 해운대구'")
    a.add_argument("--years", type=float, help="업력(년)")
    a.add_argument("--pre", action="store_true", help="예비창업자")
    a.add_argument("--employees", type=int, help="상시 근로자 수")
    a.add_argument("--revenue", type=float, help="최근 매출(억원)")
    a.add_argument("--type", action="append", choices=sorted(auto_basic.TYPES), help="기업 유형(여러 번 쓸 수 있음)")
    a.add_argument("--sme", choices=["있음", "예정"], help="중소기업확인서")
    a.add_argument("--age", type=int, help="대표자 나이")
    a.add_argument("--all", action="store_true", help="확인 필요·미충족의 까닭도 모두 보기")
    x = a.parse_args()
    region, unclear = resolve_region(x.region)
    if not region or unclear:
        a.error(f"지역을 알 수 없습니다: {x.region}. '대구 동구'처럼 시·도를 함께 적어 주세요.")
    p = Profile(region=region, business_age_years=x.years, pre_founder=x.pre, founder_age=x.age, applicant_type=["예비창업자"] if x.pre else ["일반기업"],
                business_types=x.type, employees=x.employees, revenue_krw=None if x.revenue is None else x.revenue * 1e8,
                sme_status={"있음": "certified", "예정": "expected"}.get(x.sme))
    out: dict[str, list] = {}
    rows, reads = load()
    for r in rows:
        tables = [d.get(r["notice_id"]) for d in reads]
        v, why = auto_table.Judge(r, tables).verdict(p)
        out.setdefault(v, []).append((r["notice_meta"]["title"], why, next((t["exclusions"] for t in tables if t and t["exclusions"]), [])))
    hint = {auto_table.OK: "", auto_table.BASIC: "직접 확인: "}
    print(f"지역: {rg().nodes[region]['name']} · 공고 {sum(map(len, out.values()))}건")
    for v, label in ((auto_table.OK, "조건 충족"), (auto_table.BASIC, "기본 조건 충족"), (auto_table.ASK, "기본 조건 확인 필요"), (auto_table.BAD, "조건 미충족")):
        got = out.get(v, [])
        print(f"\n■ {label} {len(got)}건")
        for title, why, no in got if x.all or v in hint else got[:5]:
            print(f"  - {title}")
            for w in list(dict.fromkeys(why))[:3]:
                print(f"      {hint.get(v, '')}{' '.join(w.split())[:110]}")
            if v in hint and no:  # 제외 조건은 판정을 막지 않고 알리기만 한다
                print(f"      이런 기업은 제외: {' / '.join(' '.join(w.split())[:50] for w in no[:2])}{f' 외 {len(no) - 2}가지' if len(no) > 2 else ''}")
        if len(got) > 5 and not x.all and v not in hint:
            print(f"  … {len(got) - 5}건 더 있음(--all)")


if __name__ == "__main__":
    main()
