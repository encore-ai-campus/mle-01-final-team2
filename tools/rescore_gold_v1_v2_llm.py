"""검수 전(v1) 대 검수 후(v2) 후보 정답으로 LLM 조건 추출을 채점한다(참고용, 공식 점수 아님).

정답 근거 청크(공고 20개, 청크 45개)마다 모델이 정답 스키마 모양으로 조건을 뽑고, 같은 예측을 두 정답으로 채점한다.
프롬프트에는 정답 예시를 넣지 않는다(스키마 값 목록과 직접 쓴 일반 예시만).

채점 세 단계(같은 공고 안에서 일대일 최대 매칭):
- strict: 기존 엄격 매처(`evaluate_condition_pipeline.match_conditions`)의 완전 일치. 적용 범위 문구까지 같아야 한다
- find: 조건 유형·분류가 같고 근거 글자 구간이 겹침(같은 청크)
- value: find + 연산자·값이 같음(값 비교는 정답 값이 문자열·숫자·배열·참거짓인 것만 대상)

사용:
  uv run python tools/rescore_gold_v1_v2_llm.py run --repeat 3      # 모델 키: EVAL_LLM_API_KEY 또는 OPENAI_API_KEY
  uv run python tools/rescore_gold_v1_v2_llm.py report
"""
from __future__ import annotations

import argparse
import asyncio
import collections as C
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import evaluate_condition_pipeline as legacy

GOLD = {"v1": ROOT / "outputs/condition_gold_normalization_candidates_20261207/gold_condition_candidates.jsonl",
        "v2": ROOT / "outputs/condition_gold_normalization_candidates_v2_20261207/gold_condition_candidates_v2.jsonl"}
CHUNKS = [ROOT / "data/cleaned/20261130/chunks.jsonl", ROOT / "data/cleaned/20261129/chunks.jsonl"]
OUT = ROOT / "data/eval/gold_v1_v2_rescore_20261210/llm"
PROMPT_VERSION = "condition-extract-goldschema-v0.1"

SYSTEM = """너는 정부 지원사업 공고 문단에서 신청 자격 조건을 뽑는다. 문단 하나를 받으면 그 안의 조건을 원자 조건 단위로 JSON으로만 답한다.

원자 조건 = 한 가지 성질(분류 하나)에 대한 조건 하나. 한 문장에 업력과 기업 유형이 같이 있으면 조건 두 개로 나눈다. 같은 분류의 값 여러 개를 "또는"으로 나열하면 IN 하나로 묶는다.

각 조건의 항목:
- condition_type: ELIGIBILITY(신청 자격) | EXCLUSION(제외·불가 대상) | PREFERENCE(우대·가점) | UNCLASSIFIED(조건인지 불분명)
- category: BUSINESS_LOCATION(사업장 소재지) | APPLICANT_ADDRESS(신청인 주소지) | BUSINESS_AGE(업력·창업 후 기간) | BUSINESS_TYPE(중소기업·소상공인·벤처기업 같은 기업 유형) | APPLICANT_TYPE(예비창업자·개인·단체 같은 신청자 유형) | INDUSTRY(업종) | BUSINESS_REGISTRATION(사업자등록 여부) | CERTIFICATION(인증·지정 보유) | FINANCIAL_STATUS(신용점수·매출 같은 재무 상태) | QUALITATIVE_QUALIFICATION(위 분류로 정형화하기 어려운 서술형 자격)
- operator: EQ | IN | LT | LTE | GT | GTE | EXISTS | null(서술형이라 정할 수 없음)
- value: 문자열, 숫자, 문자열 배열, true/false 또는 null. 지역은 정식 이름(예: "서울특별시", "경기도")
- value_type: STRING | NUMBER | ARRAY | BOOLEAN | OBJECT | UNKNOWN
- unit: YEAR | MONTH | POINT | KRW | USD | PERSON | null
- evidence_text: 이 조건의 근거가 되는 문단 속 글자를 **한 글자도 바꾸지 않고** 그대로 옮긴 구간(문단의 부분 문자열이어야 한다)

조건이 없으면 {"conditions": []}.

예시 문단: "부산광역시에 본사를 둔 창업 5년 이내 중소기업(단, 휴·폐업 기업 제외)"
답: {"conditions": [
 {"condition_type":"ELIGIBILITY","category":"BUSINESS_LOCATION","operator":"EQ","value":"부산광역시","value_type":"STRING","unit":null,"evidence_text":"부산광역시에 본사를 둔"},
 {"condition_type":"ELIGIBILITY","category":"BUSINESS_AGE","operator":"LTE","value":5,"value_type":"NUMBER","unit":"YEAR","evidence_text":"창업 5년 이내"},
 {"condition_type":"ELIGIBILITY","category":"BUSINESS_TYPE","operator":"EQ","value":"중소기업","value_type":"STRING","unit":null,"evidence_text":"중소기업"},
 {"condition_type":"EXCLUSION","category":"QUALITATIVE_QUALIFICATION","operator":null,"value":"휴·폐업 기업","value_type":"STRING","unit":null,"evidence_text":"휴·폐업 기업 제외"}]}"""


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()]


def load() -> tuple[dict, dict]:
    gold = {k: _jsonl(p) for k, p in GOLD.items()}
    docs = {e["document_id"] for v in gold.values() for g in v for e in g["evidence_references"]}
    chunks: dict[str, dict] = {}
    for f in CHUNKS:
        for line in filter(str.strip, f.read_text(encoding="utf-8").split("\n")):
            x = json.loads(line)
            if x["chunk_id"] in docs:
                chunks.setdefault(x["chunk_id"], x)
    if len(chunks) != len(docs):
        raise SystemExit(f"청크 부족: {len(chunks)}/{len(docs)}")
    return gold, chunks


def _parse(text: str) -> list[dict]:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    return (json.loads(m.group(0)) if m else {}).get("conditions") or []


def to_pred(raw: dict, chunk: dict, k: int) -> dict | None:
    ev = raw.get("evidence_text") or ""
    a = chunk["text"].find(ev) if ev else -1
    if a < 0:
        return None  # 근거를 원문에서 못 찾으면 버린다(지어낸 근거)
    return {"condition_id": f"{chunk['chunk_id']}#{k}", "notice_id": chunk["notice_id"],
            "condition_type": raw.get("condition_type"), "category_id": raw.get("category"), "field": raw.get("category"),
            "operator": raw.get("operator"), "value": raw.get("value"), "value_type": raw.get("value_type") or "UNKNOWN",
            "unit": raw.get("unit"), "reference_date": {"value": None, "date_type": "UNKNOWN"},
            "applicability_scope": None, "raw_text": ev,
            "source": {"source_field": chunk["chunk_id"] + ":text", "location": {"start_char": a, "end_char": a + len(ev)},
                       "evidence_text": ev}}


async def run(repeat: int, start: int, workers: int) -> None:
    from agent.llm.router import load_router

    _, chunks = load()
    OUT.mkdir(parents=True, exist_ok=True)
    for i in range(start, repeat + 1):
        router = load_router()
        sem = asyncio.Semaphore(workers)

        async def one(cid: str, c: dict, router=router, sem=sem) -> dict:
            async with sem:
                try:
                    r = await router.generate("extract", [{"role": "system", "content": SYSTEM},
                                                          {"role": "user", "content": "문단:\n" + c["text"]}])
                    raws = _parse(r.text)
                    return {"chunk_id": cid, "raw": raws, "error": None}
                except Exception as e:  # noqa: BLE001 — 실패 청크는 기록하고 예측 0개로 둔다
                    return {"chunk_id": cid, "raw": [], "error": f"{type(e).__name__}: {str(e)[:200]}"}

        res = await asyncio.gather(*(one(cid, c) for cid, c in sorted(chunks.items())))
        errors = sum(bool(x["error"]) for x in res)
        doc = {"made_at": datetime.now().isoformat(timespec="seconds"), "repeat": i, "prompt_version": PROMPT_VERSION,
               "model": os.environ.get("EVAL_LLM_MODEL") or "gpt-6-luna(config/models.eval.yaml 기본값)",
               "errors": errors, "rows": res}
        (OUT / f"run_{i}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[{i}/{repeat}] 청크 {len(res)}, 조건 {sum(len(x['raw']) for x in res)}, 실패 {errors}", flush=True)


def _norm(v):
    if isinstance(v, list):
        return tuple(sorted(legacy.normalize_string(x) or "" for x in v))
    if isinstance(v, bool):
        return v
    if isinstance(v, int | float):
        return float(v)
    return legacy.normalize_string(v)


def _overlap(g: dict, p: dict) -> bool:
    gs, ps = legacy.evidence(g, gold=True), legacy.evidence(p, gold=False)
    return gs[0] == ps[0] and max(gs[1], ps[1]) < min(gs[2], ps[2])


def _match(gl: list[dict], pl: list[dict], level: str) -> int:
    if level == "strict":
        return len(legacy.match_conditions(gl, pl)["full_pairs"])
    edges: dict[int, list[int]] = {}
    for gi, g in enumerate(gl):
        for pi, p in enumerate(pl):
            ok = (g["condition_type"] == p["condition_type"] and g["category"] == p["category_id"] and _overlap(g, p))
            if ok and level == "value":
                ok = g["value_type"] in {"STRING", "NUMBER", "ARRAY", "BOOLEAN"} and g["operator"] == p["operator"] \
                    and _norm(g["value"]) == _norm(p["value"])
            if ok:
                edges.setdefault(gi, []).append(pi)
    return len(legacy._maximum_matching(edges))


def score(gl: list[dict], preds: dict[str, list[dict]]) -> dict:
    by = C.defaultdict(list)
    for g in gl:
        by[g["evidence_references"][0]["document_id"].split("#")[0]].append(g)
    npred = sum(map(len, preds.values()))
    out = {"gold": len(gl), "pred": npred,
           "gold_value_comparable": sum(g["value_type"] in {"STRING", "NUMBER", "ARRAY", "BOOLEAN"} for g in gl)}
    for level in ("strict", "find", "value"):
        tp = sum(_match(by.get(n, []), preds.get(n, []), level) for n in set(by) | set(preds))
        p = tp / npred if npred else 0.0
        r = tp / len(gl) if gl else 0.0
        out[level] = {"tp": tp, "precision": round(p, 4), "recall": round(r, 4),
                      "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0}
    # 값 비교가 가능한 정답만 분모로 둔 값 재현율(정답을 그대로 넣어도 value 재현율은 이 비율이 상한이다)
    out["value"]["recall_on_comparable"] = round(out["value"]["tp"] / out["gold_value_comparable"], 4) if out["gold_value_comparable"] else 0.0
    # 분류별 찾기 재현율
    cat = {}
    for c in sorted({g["category"] for g in gl}):
        sub = [g for g in gl if g["category"] == c]
        sb = C.defaultdict(list)
        for g in sub:
            sb[g["evidence_references"][0]["document_id"].split("#")[0]].append(g)
        cat[c] = f"{sum(_match(sb[n], preds.get(n, []), 'find') for n in sb)}/{len(sub)}"
    out["find_recall_by_category"] = cat
    return out


def report() -> dict:
    gold, chunks = load()
    runs = sorted(OUT.glob("run_*.json"))
    res = {"note": "참고용. 공식 점수 아님(두 정답 모두 UNREVIEWED 후보). 같은 LLM 예측을 두 정답으로 채점",
           "prompt_version": PROMPT_VERSION, "runs": []}
    for rp in runs:
        d = json.loads(rp.read_text(encoding="utf-8"))
        preds: dict[str, list[dict]] = C.defaultdict(list)
        dropped = 0
        for row in d["rows"]:
            c = chunks[row["chunk_id"]]
            for k, raw in enumerate(row["raw"]):
                p = to_pred(raw, c, k)
                if p is None:
                    dropped += 1
                else:
                    preds[c["notice_id"]].append(p)
        res["runs"].append({"repeat": d["repeat"], "errors": d["errors"], "evidence_not_found_dropped": dropped,
                            "v1": score(gold["v1"], preds), "v2": score(gold["v2"], preds)})
    for v in ("v1", "v2"):
        res[f"mean_{v}"] = {lv: {m: round(sum(r[v][lv][m] for r in res["runs"]) / len(res["runs"]), 4)
                                 for m in ("precision", "recall", "f1")} for lv in ("strict", "find", "value")} if runs else None
    (OUT / "report.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--repeat", type=int, default=3)
    r.add_argument("--start", type=int, default=1)
    r.add_argument("--workers", type=int, default=4)
    sub.add_parser("report")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        asyncio.run(run(a.repeat, a.start, a.workers))
    res = report()
    print(json.dumps({k: res[k] for k in ("mean_v1", "mean_v2")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
