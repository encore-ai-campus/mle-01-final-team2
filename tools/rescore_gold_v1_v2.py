"""검수 전(v1) 대 검수 후(v2) 후보 정답으로 같은 규칙 추출 결과를 채점한다(참고용, 공식 점수 아님).

정답 후보는 outputs/condition_gold_normalization_candidates*_20261207/(로컬, git 제외)에 둔다.
사용: uv run python tools/rescore_gold_v1_v2.py [정답 폴더 상위=outputs] [결과 json]
"""
import collections as C
import json
import sys
from pathlib import Path

ROOT = Path.cwd(); sys.path.insert(0, str(ROOT))
from tools import evaluate_condition_pipeline as legacy
from tools.extract_condition_candidates import extract_one

S = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "outputs"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "data/eval/gold_v1_v2_rescore_20261210/result.json"
OUT.parent.mkdir(parents=True, exist_ok=True)
G = {"v1": S/"condition_gold_normalization_candidates_20261207/gold_condition_candidates.jsonl",
     "v2": S/"condition_gold_normalization_candidates_v2_20261207/gold_condition_candidates_v2.jsonl"}
gold = {k: [json.loads(line) for line in p.read_text(encoding="utf-8").split("\n") if line.strip()] for k, p in G.items()}
docs = {e["document_id"] for v in gold.values() for g in v for e in g["evidence_references"]}
chunks = {}
for f in ["data/cleaned/20261130/chunks.jsonl", "data/cleaned/20261129/chunks.jsonl"]:
    for line in filter(str.strip, Path(f).read_text(encoding="utf-8").split("\n")):
        x = json.loads(line)
        if x["chunk_id"] in docs: chunks.setdefault(x["chunk_id"], x)
assert len(chunks) == len(docs), (len(chunks), len(docs))
preds = C.defaultdict(list)
for cid, c in sorted(chunks.items()):
    row = {"notice_id": c["notice_id"], "raw_text": c["text"], "source_system": c["source_system"], "evidence": [{"chunk_ids": [cid]}]}
    for p in extract_one(row):
        p["source"]["source_field"] = cid + ":text"   # 정답과 같은 근거 좌표(청크 안 글자 위치)
        preds[c["notice_id"]].append(p)
def score(gl):
    by = C.defaultdict(list)
    for g in gl: by[g["evidence_references"][0]["document_id"].split("#")[0]].append(g)
    tp = part = fp = fn = 0; cats = C.Counter(); diffs = C.Counter()
    for nid in sorted(set(by) | set(preds)):
        m = legacy.match_conditions(by.get(nid, []), preds.get(nid, []))
        tp += len(m["full_pairs"]); part += len(m["partial_pairs"])
        fn += len(m["unmatched_gold"]); fp += len(m["unmatched_predictions"])
        for pr in m["pairs"]:
            if pr["match_status"] == "PARTIAL": diffs.update(pr["differences"])
        for gi in m["unmatched_gold"]: cats[by[nid][gi]["category"]] += 1
    P = tp/(tp+fp) if tp+fp else 0; R = tp/(tp+fn) if tp+fn else 0
    loose_r = (tp+part)/(tp+fn) if tp+fn else 0
    return {"gold": len(gl), "pred": sum(map(len, preds.values())), "tp_full": tp, "partial": part,
            "precision": round(P, 4), "recall": round(R, 4), "f1": round(2*P*R/(P+R), 4) if P+R else 0,
            "loose_recall_full_or_partial": round(loose_r, 4), "partial_diff_fields": dict(diffs.most_common()),
            "missed_by_category": dict(cats.most_common()),
            "gold_by_category": dict(C.Counter(g["category"] for g in gl).most_common())}
res = {"note": "참고용. 공식 점수 아님(후보 정답 UNREVIEWED). 같은 규칙 추출(tools/extract_condition_candidates.extract_one)을 공고 청크 45개에 돌려 두 정답으로 채점",
       "notices": len({c["notice_id"] for c in chunks.values()}), "chunks": len(chunks),
       "v1": score(gold["v1"]), "v2": score(gold["v2"])}
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(res, ensure_ascii=False, indent=1))
