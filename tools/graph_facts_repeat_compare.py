"""그래프 근거(notice_qa graph_facts, GraphRAG 2단계) 반복 측정 짝 비교(2026-12-14).

그래프 근거가 붙는 자격 문항 12개를 끔·켬·켬(v2)으로 3번씩 돌린 실행(tools/eval_notice_qa.py run --qids …)과
RAGAS 방식 채점(tools/eval_ragas.py judge)을 읽어, 문항마다 3회 평균을 짝지어 비교한다(부트스트랩 95% 구간).
같은 조건 3회 사이의 문항별 흔들림(최대-최소)도 함께 적는다.

--full: 자격·제외 47문항 전체를 끔 3회 vs 켬(v3: 질문한 조건 외 다른 등록 조건도 가져오고 한 문장 덧붙이는 규칙 9) 3회로 비교.

--b4: --full과 같되 운영처럼 검색 그래프 신호(RAG_GRAPH_BOOST=4)를 켠 채 끔 3회 vs 켬(v4: v3 + 덧붙임 규칙을
그래프 근거 없는 자격 답에도) 3회.

--holdout: 확인용 문항(data/eval/notice_qa/holdout_v1, v1에 없던 공고 20개의 자격·제외 40문항, 검수 전)으로
--b4와 같은 비교. 규칙·필터는 v1로 정한 그대로 두고 잰다(과적합 확인).

사용: python tools/graph_facts_repeat_compare.py [--full|--b4|--holdout] [실행 결과 폴더(기본 data/eval/notice_qa/v1/runs/graph_facts_1214)]
"""
import json
import random
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HOLDOUT = "--holdout" in sys.argv
B4 = "--b4" in sys.argv
FULL = "--full" in sys.argv or B4 or HOLDOUT
_args = [a for a in sys.argv[1:] if a not in ("--full", "--b4", "--holdout")]
R = _args[0] if _args else ("data/eval/notice_qa/holdout_v1/runs" if HOLDOUT else "data/eval/notice_qa/v1/runs/graph_facts_1214")
QIDS = ["Q001", "Q011", "Q013", "Q018", "Q021", "Q025", "Q034", "Q041", "Q045", "Q050", "Q057", "Q070"]
# off: 그래프 근거 끔 / on: 켬, 정보 없는 조건 거름(일반인·일반기업이 함께 있는 신청 대상 등)
# on_v2: 켬, K-Startup API의 일반 신청자 분류만 있는 신청 대상도 거름(12-14 Q034 오답 뒤)
ARMS = {"off": ["graph_off", "rep_off_2", "rep_off_3"], "on": ["graph_on_filtered", "rep_on_2", "rep_on_3"],
        "on_v2": ["rep_onv2_1", "rep_onv2_2", "rep_onv2_3"]}
# 47문항 전체: v3 = on_v2 + 자격 질문이면 조건 전체를 가져오고 그 밖의 조건을 한 문장 덧붙임(규칙 9)
ARMS_FULL = {"off": ["graph_off", "full_off_2", "full_off_3"], "on_v3": ["full_onv3_1", "full_onv3_2", "full_onv3_3"]}
ARMS_HOLDOUT = {"off": ["off_1", "off_2", "off_3"], "on_v4": ["on_1", "on_2", "on_3"]}
ARMS_B4 = {"off": ["b4_off_1", "b4_off_2", "b4_off_3"], "on_v4": ["b4_onv4_1", "b4_onv4_2", "b4_onv4_3"]}


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def judged(name):
    j = load(f"{R}/{name}_ragas.json")
    return {x["qid"]: x for x in j.get("rows", j.get("judged", []))}


def runrows(name):
    return {r["qid"]: r for r in load(f"{R}/{name}.json")["rows"]}


def mean_of(v):
    return sum(v) / len(v)


arms = {a: n for a, n in (ARMS_HOLDOUT if HOLDOUT else ARMS_B4 if B4 else ARMS_FULL if FULL else ARMS).items() if all(Path(f"{R}/{x}_ragas.json").exists() for x in n)}
if FULL:  # 세 회차 모두 채점된(답한) 문항
    QIDS = sorted(set.intersection(*(set(judged(n)) for ns in arms.values() for n in ns)))
out: dict = {}
for metric in ("correctness", "faithfulness"):
    per = {arm: {q: [j[q][metric] for j in map(judged, names) if q in j and j[q].get(metric) is not None] for q in QIDS}
           for arm, names in arms.items()}
    for arm in arms:
        if arm == "off":
            continue
        diffs, rows = [], []
        for q in QIDS:
            a, b = per["off"][q], per[arm][q]
            if a and b:
                diffs.append(mean_of(b) - mean_of(a))
                rows.append((q, [round(x, 2) for x in a], [round(x, 2) for x in b], round(diffs[-1], 3)))
        random.seed(0)
        boots = sorted(mean_of([random.choice(diffs) for _ in diffs]) for _ in range(10000))
        # 같은 조건 3회 사이의 문항별 흔들림(최대-최소) 평균
        spread = {x: round(sum(max(v) - min(v) for v in per[x].values() if len(v) > 1) / len(QIDS), 3) for x in ("off", arm)}
        res = {"off": round(mean_of([mean_of(v) for v in per["off"].values() if v]), 3),
               arm: round(mean_of([mean_of(v) for v in per[arm].values() if v]), 3),
               "diff": round(mean_of(diffs), 3), "ci95": [round(boots[250], 3), round(boots[9749], 3)],
               "wins": sum(d > 0 for d in diffs), "losses": sum(d < 0 for d in diffs), "ties": sum(d == 0 for d in diffs),
               "within_arm_spread": spread}
        out.setdefault(arm, {})[metric] = res
        print(arm, metric, json.dumps(res, ensure_ascii=False))
        for r in rows:
            print("  ", *r)

for arm, names in arms.items():
    rows = [r for n in names for r in runrows(n).values() if r["qid"] in QIDS]
    out.setdefault(arm, {})["graph_context_rows"] = sum(1 for r in rows if r.get("graph_text"))
    out[arm]["graph_cited_rows"] = sum(1 for r in rows if any("#graph:" in c for c in r["cited"]))
print({a: {k: v for k, v in out[a].items() if k.startswith("graph")} for a in out})
with open(f"{R}/{'holdout_' if HOLDOUT else 'b4_' if B4 else 'full_' if FULL else ''}repeat_summary.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
