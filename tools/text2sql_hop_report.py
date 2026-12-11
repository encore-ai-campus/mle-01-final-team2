"""text2sql 비교 결과의 hop 구간별 정답 일치·Wilson 95% CI·문항 단위 짝 비교(정확 McNemar)·쿼리 모양 중앙값.

  uv run python tools/text2sql_hop_report.py data/eval/text2cypher/v2/sql/20261211
"""
import json
import math
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
D = Path(sys.argv[1])

def wilson(k, n, z=1.96):
    if not n: return (None, None)
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(c - h, 3), round(c + h, 3)

def bucket(h): return "1-2" if h <= 2 else ("5+" if h >= 5 else str(h))
runs = {arm: [json.loads(p.read_text(encoding='utf-8')) for p in sorted(D.glob(f"run_{arm}_*.json"))] for arm in ("cypher", "sql")}
per = {}   # qid -> {arm: hits}
for arm, rs in runs.items():
    for r in rs:
        for x in r["rows"]:
            if x["expect"] != "answer": continue
            d = per.setdefault(x["qid"], {"hops": x["hops"], "type": x["type"], "cypher": 0, "sql": 0, "shape": {"cypher": [], "sql": []}})
            d[arm] += bool(x["score"] and x["score"]["exact"])
            if x.get("shape"): d["shape"][arm].append(x["shape"])
R = {a: len(rs) for a, rs in runs.items()}
out = {}
for b in sorted({bucket(d["hops"]) for d in per.values()} | {"all"}):
    qs = [d for d in per.values() if b == "all" or bucket(d["hops"]) == b]
    row = {"questions": len(qs)}
    for arm in ("cypher", "sql"):
        n = len(qs) * R[arm]; k = sum(d[arm] for d in qs)
        shp = [s for d in qs for s in d["shape"][arm]]
        row[arm] = {"hits": k, "trials": n, "exact": round(k / n, 3) if n else None, "wilson95": wilson(k, n),
                    "lines_median": statistics.median(s["lines"] for s in shp) if shp else None,
                    "tokens_median": statistics.median(s["tokens"] for s in shp) if shp else None}
    # 문항 단위 짝 비교(3회 중 다수결로 맞음/틀림)
    maj = lambda d, a: d[a] * 2 > R[a]
    row["paired_majority"] = {"both": sum(maj(d, "cypher") and maj(d, "sql") for d in qs), "only_graph": sum(maj(d, "cypher") and not maj(d, "sql") for d in qs),
                              "only_sql": sum(maj(d, "sql") and not maj(d, "cypher") for d in qs), "neither": sum(not maj(d, "cypher") and not maj(d, "sql") for d in qs)}
    b_, c_ = row["paired_majority"]["only_graph"], row["paired_majority"]["only_sql"]
    # 정확 McNemar(양측, 이항)
    nn = b_ + c_
    row["mcnemar_exact_p"] = round(min(1.0, 2 * sum(math.comb(nn, i) for i in range(min(b_, c_) + 1)) / 2 ** nn), 4) if nn else None
    row["trial_diff_by_question"] = {q: (d["cypher"], d["sql"]) for q, d in sorted(per.items()) if d in qs and d["cypher"] != d["sql"]}
    out[b] = row
print(json.dumps({"runs": R, "buckets": out}, ensure_ascii=False, indent=1))
