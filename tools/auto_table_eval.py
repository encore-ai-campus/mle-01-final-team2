"""자동 판정(ADR-0021)을 저장된 표로 다시 잰다. 모델·DB·운영 서버를 부르지 않고 파일도 쓰지 않는다.

  python -m tools.auto_table_eval cases47                       # 정답 47건을 지금 운영 경로로 판정(기준일 2026-12-04)
  python -m tools.auto_table_eval cases47 --labels v1           # 두 건을 고치기 전 정답(2026-12-28 이전)으로 채점
  python -m tools.auto_table_eval fresh60 --tables 표.jsonl       # 새 60공고(12-27) 다시 채점
  python -m tools.auto_table_eval gold --tables 표.jsonl          # 정답셋 v1(230공고)에서 틀린 통과의 비율과 공고
  python -m tools.auto_table_eval share --tables 표.jsonl         # 자동 판정이 나오는 비율과 확인 필요로 남는 까닭

`--tables`는 운영 서버의 `service/auto_tables.jsonl` 사본이다. 저장소에는 없다. 47건에 쓰는 표만 저장소에 있다.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# v2는 N07-P07B·N20-P20B 정답을 확인 필요로 바꾼 것(2026-12-28 사용자 결정, 팀원 확인). 이유는 각 줄의 label_fix에 있다
LABELS47 = {v: ROOT / "data/evaluations/core_goldset_baseline_20261215" / f"frozen_profile_labels_47_fixed{x}.jsonl" for v, x in (("v1", ""), ("v2", "_v2"))}
TABLES47 = ROOT / "data/evaluations/core_goldset_47_auto_tables_20261227.jsonl"
FRESH60 = ROOT / "docs/evaluation/EVAL_자동판정_수정뒤_새60공고_20261227.json"
GOLD = ROOT / "data/goldsets/judgment/v1"
LETTER = {"충족": "O", "기본충족": "B", "확인필요": "?", "미충족": "X"}
THREE = {"O": "통과", "B": "통과", "?": "확인필요", "X": "미충족"}
LABELS = ["ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"]


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """비율의 95% 구간."""
    if not n:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return mid - half, mid + half


def score(pairs: list[tuple[str, str]], labels: list[str]) -> dict:
    """(정답, 판정) 쌍의 정확도와 macro F1."""
    c, f1 = Counter(pairs), {}
    for x in labels:
        tp, fp, fn = c[x, x], sum(v for (g, a), v in c.items() if a == x != g), sum(v for (g, a), v in c.items() if g == x != a)
        f1[x] = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 0.0
    return {"n": len(pairs), "hit": sum(g == a for g, a in pairs), "accuracy": sum(g == a for g, a in pairs) / len(pairs), "macro_f1": sum(f1.values()) / len(labels),
            "matrix": {g: {a: c[g, a] for a in labels} for g in labels}}


def by_notice_interval(groups: list[list[tuple[str, str]]], n: int = 2000) -> tuple[float, float]:
    """같은 공고의 판정은 서로 비슷하므로 공고 단위로 다시 뽑은 95% 구간."""
    rng, got = random.Random(20261227), []
    for _ in range(n):
        s = [x for g in rng.choices(groups, k=len(groups)) for x in g]
        got.append(sum(a == b for a, b in s) / len(s))
    got.sort()
    return got[int(n * .025)], got[int(n * .975) - 1]


def cases47(labels: str = "v2") -> list[dict]:
    """운영과 같은 순서(신청 양식 항목 + 자동 표)로 47건을 판정한다. 이 공고들은 운영에서 사람이 검수한 것이 없어 자동 판정이 그대로 나간다."""
    from api.schemas.eligibility import ApplicantProfile
    from api.services.auto_table_verdict import Overlay
    from api.services.eligibility import EngineEligibilityService
    from tools.auto_table import judges

    cases = read_jsonl(LABELS47[labels])
    today = date.fromisoformat(cases[0]["as_of"])
    with tempfile.TemporaryDirectory() as none:  # 저장소의 사람 검수 예시는 운영 서버에 없으므로 읽지 않는다
        service = EngineEligibilityService(use_cleaned=True, live=False, as_of=today, include_development_gold=False, service_review_root=Path(none))
    e = service._engine
    e.auto_table = Overlay(e, judges(read_jsonl(TABLES47), today)[0])
    out = []
    for c in cases:
        r = service.judge_notice(c["notice_id"], ApplicantProfile(**c["profile_input"])).model_dump(mode="json")["results"][0]
        out.append({"case_id": c["case_id"], "notice_id": c["notice_id"], "expected": c["reference_verdict"], "actual": r["verdict"], "basic": r["basic_met"],
                    "conditions": [(x["attribute"], x["status"], x["reason"]) for x in r["conditions"]]})
    return out


def fresh60(tables: Path) -> list[dict]:
    from tools.auto_table import judges
    from tools.measure_auto_close import profiles

    doc = json.loads(FRESH60.read_text(encoding="utf-8"))
    rows = {r["notice_id"]: r for r in read_jsonl(tables)}
    js, _ = judges([rows[n["notice_id"]] for n in doc["notices"]], date.fromisoformat(doc["judged_as_of"]))
    out = []
    for n in doc["notices"]:
        people = profiles({"notice_id": n["notice_id"], "gold_conditions": [{"field": "BUSINESS_LOCATION", "value": n["regions"]}]}, 60)
        out.append({"notice_id": n["notice_id"], "title": n["title"], "expected": n["expected"], "before": n["verdict"],
                    "now": "".join(LETTER[js[n["notice_id"]].verdict(p)[0]] for p in people)})
    return out


def gold(tables: Path) -> dict:
    """정답셋 v1을 운영이 읽은 표로 채점한다. 표가 없거나 그 뒤에 원문이 바뀐 공고는 뺀다. 오승인 = 통과로 낸 것 중 정답이 통과가 아닌 비율."""
    from tools.auto_table import judges
    from tools.graphrag.evaluator import Profile

    man = json.loads((GOLD / "manifest.json").read_text(encoding="utf-8"))
    cases = {r["notice_id"]: r["cases"] for r in read_jsonl(GOLD / "cases.jsonl")}
    rows = {r["notice_id"]: r for r in read_jsonl(tables)}
    out = {}
    for name, sets in (("사람 정답 50", ["human50"]), ("AI 정답 180", [s for s in man["sets"] if s != "human50"])):
        notices = [n for n in read_jsonl(GOLD / "notices.jsonl") if n["set"] in sets]
        use = [n for n in notices if rows.get(n["notice_id"], {}).get("source_hash") == n["source_hash"]]
        js, failed = judges([rows[n["notice_id"]] for n in use], date.fromisoformat(man["judged_as_of"]))
        pairs, wrong = [], Counter()
        for n in use:
            if n["notice_id"] not in js:
                continue
            for *values, want in cases[n["notice_id"]]:
                p = Profile(**dict(zip(man["case_columns"], values)))
                got = THREE[LETTER[js[n["notice_id"]].verdict(p)[0]]]
                pairs.append((THREE[LETTER[want]], got))
                if got == "통과" != pairs[-1][0]:
                    wrong[n["notice_id"], n["title"], want] += 1
        passed = sum(v == "통과" for _, v in pairs)
        out[name] = {"notices": len(notices), "no_table": sum(n["notice_id"] not in rows for n in notices), "source_changed": len(notices) - len(use) - sum(n["notice_id"] not in rows for n in notices),
                     "scored": len(js), "failed": failed, "passed": passed, "wrong_pass": sum(wrong.values()), "wrong_pass_rate": sum(wrong.values()) / passed if passed else None,
                     **score(pairs, ["통과", "미충족", "확인필요"]), "wrong_by_notice": [[*k, v] for k, v in wrong.most_common()]}
    return out


def people() -> dict:
    """모집 중 공고 전체를 세어 볼 가상 신청자. 실제 이용자 자료가 아니다."""
    from tools.graphrag.evaluator import Profile
    from tools.graphrag.label_eval import resolve_region

    def at(x: str) -> str:
        return resolve_region(x)[0]
    full = {"business_age_years": 4, "business_start_date": "2022-12-01", "founder_age": 42, "birth_date": "1984-05-01", "employees": 3, "revenue_krw": 3e8, "sme_status": "certified",
            "business_types": ["소상공인"], "applicant_type": ["일반기업"], "pre_founder": False, "certifications": []}
    return {"서울 마포 소상공인, 업력 4년": Profile(region=at("서울특별시 마포구"), **full),
            "부산 해운대 중소기업, 업력 12년": Profile(region=at("부산광역시 해운대구"), **{**full, "business_age_years": 12, "business_start_date": "2014-09-22", "employees": 45, "revenue_krw": 8e9, "business_types": []}),
            "수원 기업, 기업 유형 안 적음": Profile(region=at("경기도 수원시"), **{**full, "business_types": None}),
            "대구 동구 예비창업자": Profile(region=at("대구광역시 동구"), founder_age=29, pre_founder=True, applicant_type=["예비창업자"], employees=0, revenue_krw=0)}


def why_open(looks: list, title_note: str) -> str:
    """확인 필요로 남은 까닭 하나. 앞의 것이 먼저다."""
    asked = [x for x in looks if x[0] == "확인필요"]
    if any(title_note in w for x in asked for w in x[1]):
        return "지역이 제목에만 있음"
    if any(x[1] == ["신청 대상을 읽지 못함"] for x in asked):
        return "신청 대상을 읽지 못함"
    if len({x[0] for x in looks}) > 1:
        return "세 번 읽은 결과가 다름"
    kinds = {c["attribute"] for x in asked for c in x[2] if c["status"] == "UNKNOWN" and not c["check"]}
    names = {"business_type": "기업 규모·유형", "applicant_type": "신청자 유형", "employee_count": "직원 수", "certification": "인증", "business_age": "업력", "founder_age": "대표자 나이"}
    return " + ".join(sorted(names[k] for k in kinds if k in names)) or "그 밖의 조건"


def share(tables: Path, today: date) -> dict:
    """신청자마다 네 구분의 수와 확인 필요로 남은 까닭. 신청 양식 항목은 넣지 않고 표만 센다."""
    from tools.auto_table import TITLE_REGION, judges

    rows = read_jsonl(tables)
    js, failed = judges(rows, today)
    out = {}
    for name, p in people().items():
        got = {nid: j.decide(p) for nid, j in js.items()}
        out[name] = {"n": len(rows), "failed": failed, **Counter(v for v, _, _ in got.values()),
                     "auto_rate": sum(v != "확인필요" for v, _, _ in got.values()) / len(rows),
                     "auto_rate_by_source": {s: sum(got[i][0] != "확인필요" for i in got if i.startswith(s)) / max(1, sum(r["notice_id"].startswith(s) for r in rows)) for s in ("BIZINFO", "KSTARTUP")},
                     "why": dict(Counter(why_open(x, TITLE_REGION) for v, _, x in got.values() if v == "확인필요").most_common())}
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["cases47", "fresh60", "gold", "share"])
    ap.add_argument("--tables", type=Path)
    ap.add_argument("--labels", choices=list(LABELS47), default="v2", help="cases47의 정답 버전")
    ap.add_argument("--today", type=date.fromisoformat, default=date.today(), help="share의 판정 기준일")
    a = ap.parse_args()
    if a.what == "cases47":
        rows = cases47(a.labels)
        pairs = [(r["expected"], r["actual"]) for r in rows]
        s = score(pairs, LABELS)
        print(json.dumps({**s, "wilson95": wilson(s["hit"], s["n"]), "wrong_final": sum(g != v != "NEEDS_CHECK" for g, v in pairs)}, ensure_ascii=False, indent=1))
        for r in rows:
            print("  " if r["expected"] == r["actual"] else "X ", r["case_id"], r["expected"], r["actual"], "기본충족" if r["basic"] else "",
                  "" if r["expected"] == r["actual"] else r["conditions"])
        return
    if not a.tables:
        ap.error("--tables가 필요하다")
    if a.what == "gold":
        print(json.dumps(gold(a.tables), ensure_ascii=False, indent=1))
        return
    if a.what == "share":
        print(json.dumps(share(a.tables, a.today), ensure_ascii=False, indent=1))
        return
    rows = fresh60(a.tables)
    for name in ("before", "now"):
        groups = [[(THREE[g], THREE[v]) for g, v in zip(r["expected"], r[name])] for r in rows]
        s = score([x for g in groups for x in g], ["통과", "미충족", "확인필요"])
        print(name, json.dumps({**s, "interval95": by_notice_interval(groups)}, ensure_ascii=False))
    for r in rows:
        ch = Counter((g, b, v) for g, b, v in zip(r["expected"], r["before"], r["now"]) if b != v)
        if ch:
            print(r["notice_id"], r["title"], dict(ch))


if __name__ == "__main__":
    main()
