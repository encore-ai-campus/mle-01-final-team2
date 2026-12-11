"""조건 추출 SFT 데이터 늘리기 v3(사용자 결정 2026-12-11, 팀 검토 전). 사람 정답 24건만으로는 적어서 세 방법을 함께 쓴다.

1. 교사 모델 은 라벨(teach → vote): gpt-6-luna가 같은 공고를 3번 뽑고, 원문 검사(근거 문구가 원문에 있음·필드/연산자 어휘)를
   통과한 조건 중 **2번 이상 같은 조건**만 남긴다. 공고마다 안정도(합의 조건 / 한 번이라도 나온 조건)가 기준 미만이면 공고를 버린다.
   세 번 모두 조건이 없다고 하면 음성 예(빈 목록)로 둔다. 공고는 `select_label_expansion.py`로 고른 expansion_v3(300건).
2. (사람 검수는 결과가 나쁠 때 다음 단계)
3. 기존 은 라벨 거르기(filter-old): expansion_v1·v2의 은 라벨(Claude 초안 → luna 판사) 공고마다, 교사 3회 합의 결과와
   (조건 유형, 필드) 겹침 F1이 기준 이상인 공고만 남긴다.
4. 합성(synth): 사람 정답 24건과 거른 은 라벨에서 숫자·지역만 바꾼 변형(`sft_synthetic_variants`의 규칙). 실데이터의 20% 이하.

평가셋(eval-set): 검수 후 정답 v2(공고 20개, 근거 청크 45개, 조건 143개)를 청크 단위 SFT 모양으로 쓴다. 학습 데이터와
공고·원문이 겹치지 않게 build가 뺀다. 채점(score-eval)은 `rescore_gold_v1_v2_llm.score`(찾기·값 일대일 매칭)와 같다.

    python tools/sft_expand_v3.py teach --dir data/goldsets/conditions/expansion_v3 [--repeat 3 --workers 8]
    python tools/sft_expand_v3.py vote  --dir data/goldsets/conditions/expansion_v3
    python tools/sft_expand_v3.py teach --dir data/goldsets/conditions/expansion_v1   # 3번용(v2도)
    python tools/sft_expand_v3.py filter-old
    python tools/sft_expand_v3.py eval-set
    python tools/sft_expand_v3.py build        # → data/sft/conditions_v3/
    python tools/sft_expand_v3.py score-eval --pred <jsonl: {"chunk_id", "output"}>

보내는 것은 공개 공고 문장뿐이다. 키는 `.env`의 OPEN_API만 읽고 출력·파일에 남기지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_sft_dataset as b
import condition_recall_analysis as ra
import silver_labels as sl

GS = ROOT / "data" / "goldsets" / "conditions"
OUT = ROOT / "data" / "sft" / "conditions_v3"
BASE = ROOT / "data" / "sft" / "conditions_v2_rebased_20261208"
GOLD_V2 = ROOT / "outputs/condition_gold_normalization_candidates_v2_20261207/gold_condition_candidates_v2.jsonl"
PROMPT_VERSION = "teacher-sft-conditions-v3.0"
MIN_STABILITY = 0.6     # 공고 안정도 기준(합의 조건 / 한 번이라도 나온 조건)
MIN_OLD_F1 = 0.5        # 기존 은 라벨과 교사 합의의 (유형, 필드) 겹침 F1 기준
SYN_CAP = 0.2           # 합성은 실데이터의 20% 이하
SYN_SEEDS = (20261211, 20261212, 20261213)


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()] if p.exists() else []


def _write_jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def _norm_text(t: str) -> str:
    return " ".join(t.split())


# ----------------------------------------------------------------------------- 1. 교사
def teacher_messages(text: str) -> list[dict]:
    m = json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))
    desc = "\n".join(f"- {f}: {s['desc']}" for f, s in m["fields"].items())
    rules = ("관례: 원문에 적힌 조건만 단다(추측 금지). field·category는 아래 목록의 이름만 쓰고 둘을 같게 둔다. "
             "condition_type은 ELIGIBILITY(자격)·EXCLUSION(제외·불가)·PREFERENCE(우대) 중 하나. "
             "operator는 EQ·IN·NOT_IN·GTE·GT·LTE·LT·BETWEEN 또는 null. 범위는 BETWEEN과 {\"lower\":..,\"upper\":..}, 붙여 쓴 묶음은 IN 목록, "
             "지역은 행정구역 정식 명칭. unit은 YEAR·KRW·PERSON·PERCENT 등 또는 null. "
             "raw_text는 입력 문장의 글자를 그대로(띄어쓰기 포함) 옮기고, 항목 기호·'공고일 기준' 같은 기준 시점 문구는 뺀다.")
    return [{"role": "system", "content": b.SYSTEM + "\n" + rules + "\n허용 field 목록:\n" + desc},
            {"role": "user", "content": text}]


def _parse(text: str) -> list[dict] | None:
    try:
        obj = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    c = obj.get("conditions") if isinstance(obj, dict) else None
    return [x for x in c if isinstance(x, dict)] if isinstance(c, list) else None


def teach(d: Path, repeat: int, workers: int, client=None) -> dict:
    """공고마다 repeat번 뽑는다. 이미 있는 (공고, 회차)는 건너뛴다(이어 돌리기)."""
    if client is None:
        key = sl.load_key()
        if not key:
            raise SystemExit(".env에 OPEN_API가 없습니다")
        client = sl.OpenAIJudge(key)
    pk = sl.packets(d)
    out = d / "teacher_runs.jsonl"
    done = {(r["notice_id"], r["run"]) for r in _jsonl(out) if r.get("ok")}
    todo = [(nid, i) for nid in pk for i in range(1, repeat + 1) if (nid, i) not in done]

    def one(job):
        nid, i = job
        t0 = time.perf_counter()
        try:
            raw = client.complete(teacher_messages(pk[nid]["source_text"]))
            conds, err = _parse(raw), None
        except Exception as exc:  # noqa: BLE001 — 공고 하나가 실패해도 계속
            conds, err = None, f"{type(exc).__name__}: {str(exc)[:80]}"
        return {"notice_id": nid, "run": i, "ok": conds is not None, "conditions": conds, "error": err,
                "model": getattr(client, "model", "?"), "prompt_version": PROMPT_VERSION,
                "seconds": round(time.perf_counter() - t0, 1)}

    n_ok = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex, out.open("a", encoding="utf-8", newline="\n") as f:
        for k, r in enumerate(ex.map(one, todo), 1):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            n_ok += r["ok"]
            if k % 50 == 0 or k == len(todo):
                print(f"  {k}/{len(todo)} (성공 {n_ok})", flush=True)
    return {"dir": d.name, "notices": len(pk), "calls": len(todo), "ok": n_ok}


def _gold_shape(c: dict) -> dict:
    """정답과 같은 값 모양으로: BETWEEN은 {"lower": {"value", "inclusive"}, "upper": {...}}(교사는 {"lower": 1, "upper": 2}로 내기도 한다)."""
    v = c.get("value")
    if c.get("operator") == "BETWEEN" and isinstance(v, dict):
        def side(x):
            return x if isinstance(x, dict) and "value" in x else {"value": x, "inclusive": True}
        return {**c, "value": {"lower": side(v.get("lower")), "upper": side(v.get("upper"))}}
    return c


def _key(c: dict) -> tuple:
    v = c.get("value")
    if isinstance(v, list):
        v = sorted(map(str, v))
    elif isinstance(v, dict):
        v = sorted(v.items())
    elif isinstance(v, int | float) and not isinstance(v, bool):
        v = float(v)
    return (c.get("condition_type"), c.get("field"), c.get("operator"), json.dumps(v, ensure_ascii=False, sort_keys=True), c.get("unit"))


def _valid(c: dict, text: str, allowed: set[str]) -> bool:
    q = c.get("raw_text")
    return (isinstance(q, str) and bool(q) and q in text and c.get("condition_type") in sl.TYPES
            and c.get("field") in allowed and c.get("operator") in sl.OPERATORS
            and (c.get("operator") is None) == (c.get("value") is None))


def vote_one(text: str, runs: list[list[dict]], allowed: set[str]) -> dict:
    """runs: 성공한 회차의 조건 목록들. 돌려주는 것: {"keep": bool, "reason", "agreed": [spec], "stability", ...}."""
    if len(runs) < 2:
        return {"keep": False, "reason": "PARSE_FAILED", "agreed": [], "stability": 0.0}
    need = math.ceil(len(runs) * 2 / 3)
    count, quotes, invalid, total = Counter(), {}, 0, 0
    runs = [[_gold_shape(c) for c in conds] for conds in runs]
    for conds in runs:
        seen = set()
        for c in conds:
            total += 1
            if not _valid(c, text, allowed):
                invalid += 1
                continue
            k = _key(c)
            quotes.setdefault(k, Counter())[c["raw_text"]] += 1
            if k not in seen:
                seen.add(k)
                count[k] += 1
    if total == 0:
        return {"keep": len(runs) == 3, "reason": "NEGATIVE" if len(runs) == 3 else "TOO_FEW_RUNS", "agreed": [], "stability": 1.0}
    agreed = [k for k, n in count.items() if n >= need]
    stability = len(agreed) / len(count) if count else 0.0
    specs = []
    for k in sorted(agreed, key=lambda k: text.find(quotes[k].most_common(1)[0][0])):
        kind, field, op, _, unit = k
        quote = quotes[k].most_common(1)[0][0]
        # 값은 처음 나온 회차의 원래 모양(숫자·목록)을 쓴다
        value = next(c.get("value") for conds in runs for c in conds if _valid(c, text, allowed) and _key(c) == k)
        specs.append([kind, field, op, value, unit, quote])
    keep = bool(specs) and stability >= MIN_STABILITY
    return {"keep": keep, "reason": "OK" if keep else ("NO_AGREEMENT" if not specs else "UNSTABLE"),
            "agreed": specs, "stability": round(stability, 3), "invalid_share": round(invalid / total, 3)}


def _runs_by_notice(d: Path) -> dict[str, list[list[dict]]]:
    last: dict[tuple, dict] = {}
    for r in _jsonl(d / "teacher_runs.jsonl"):
        if r.get("ok"):
            last[(r["notice_id"], r["run"])] = r
    out: dict[str, list[list[dict]]] = {}
    for (nid, _), r in sorted(last.items()):
        out.setdefault(nid, []).append(r["conditions"])
    return out


def _silver_row(p: dict, rows: list[dict], status: str) -> dict:
    return {**{k: p.get(k) for k in ("notice_id", "source_system", "source_field", "source_text", "title", "stratum")},
            "review_status": status, "evaluation_version": "1.2", "gold_conditions": rows}


def vote(d: Path) -> dict:
    pk = sl.packets(d)
    allowed = set(json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"])
    runs = _runs_by_notice(d)
    out, reasons, stab = [], Counter(), []
    for nid in sorted(pk):
        v = vote_one(pk[nid]["source_text"], runs.get(nid, []), allowed)
        reasons[v["reason"]] += 1
        if not v["keep"]:
            continue
        stab.append(v["stability"])
        rows, errors = sl.resolve({"notices": {nid: v["agreed"]}}, pk)
        if errors:  # resolve가 어휘·근거를 다시 본다. 문제가 있으면 그 공고는 뺀다
            reasons["RESOLVE_ERROR"] += 1
            continue
        out.append(_silver_row(pk[nid], rows[nid], "SILVER_TEACHER_VOTE"))
    _write_jsonl(d / "teacher_silver.jsonl", out)
    stats = {"dir": d.name, "notices": len(pk), "kept": len(out), "reasons": dict(reasons),
             "conditions": sum(len(r["gold_conditions"]) for r in out),
             "negatives": sum(not r["gold_conditions"] for r in out),
             "stability_mean": round(sum(stab) / len(stab), 3) if stab else None,
             "min_stability": MIN_STABILITY, "prompt_version": PROMPT_VERSION}
    (d / "teacher_vote_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


# ----------------------------------------------------------------------------- 3. 기존 은 라벨 거르기
def _pair_f1(a: list[tuple], b_: list[tuple]) -> float:
    ca, cb = Counter(a), Counter(b_)
    tp = sum((ca & cb).values())
    if not a and not b_:
        return 1.0
    p, r = (tp / len(b_) if b_ else 0.0), (tp / len(a) if a else 0.0)
    return 2 * p * r / (p + r) if p + r else 0.0


def filter_old(dirs: list[Path]) -> dict:
    allowed = set(json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"])
    stats = {}
    for d in dirs:
        pk, runs = sl.packets(d), _runs_by_notice(d)
        kept, f1s = [], []
        for r in _jsonl(d / "silver_labels.jsonl"):
            v = vote_one(r["source_text"], runs.get(r["notice_id"], []), allowed)
            old = [(g["condition_type"], g["field"]) for g in r["gold_conditions"]]
            new = [(s[0], s[1]) for s in v["agreed"]]
            f1 = _pair_f1(old, new) if len(runs.get(r["notice_id"], [])) >= 2 else None
            if f1 is not None:
                f1s.append(f1)
            if f1 is not None and f1 >= MIN_OLD_F1:
                kept.append(r | {"teacher_pair_f1": round(f1, 3)})
        _write_jsonl(d / "silver_filtered.jsonl", kept)
        stats[d.name] = {"silver": len(_jsonl(d / "silver_labels.jsonl")), "compared": len(f1s), "kept": len(kept),
                         "f1_mean": round(sum(f1s) / len(f1s), 3) if f1s else None, "min_f1": MIN_OLD_F1,
                         "packets": len(pk)}
    return stats


# ----------------------------------------------------------------------------- 4. 합성
def synth(rows: list[dict], cap: int) -> tuple[list[dict], dict]:
    import sft_synthetic_variants as sv

    made, kinds, tried = [], Counter(), 0
    for seed in SYN_SEEDS:
        for r in sorted(rows, key=lambda x: x["notice_id"]):
            tried += 1
            base = {**r, "gold_conditions": r.get("gold_conditions", []) + r.get("missed_condition_candidates", [])}
            got = sv.num_variant(base, seed) or sv.reg_variant(base, seed)
            if got is None:
                continue
            new, change = got
            ex = b.example(new)
            ex["metadata"] |= {"notice_id": f"{r['notice_id']}#syn{seed}", "label_source": f"SYNTHETIC_FROM_{r['_from']}",
                               "synthetic_of": r["notice_id"], "transform": change}
            made.append(ex)
            kinds[change["kind"]] += 1
    # 같은 원문이 여러 번 나온 변형은 하나만
    uniq, seen = [], set()
    for e in made:
        t = _norm_text(e["messages"][1]["content"])
        if t not in seen:
            seen.add(t)
            uniq.append(e)
    rng = random.Random(20261211)
    rng.shuffle(uniq)
    return uniq[:cap], {"tried": tried, "made_unique": len(uniq), "kept": min(cap, len(uniq)), "kinds": dict(kinds)}


# ----------------------------------------------------------------------------- 평가셋
def _gold_v2() -> tuple[list[dict], dict[str, dict]]:
    import rescore_gold_v1_v2_llm as rl

    gold, chunks = rl.load()
    return gold["v2"], chunks


def eval_set() -> dict:
    gl, chunks = _gold_v2()
    by: dict[str, list[dict]] = {}
    for g in gl:
        by.setdefault(g["evidence_references"][0]["document_id"], []).append(g)
    rows = []
    for cid in sorted(chunks):
        c = chunks[cid]
        conds = [{"condition_type": g["condition_type"], "category": g["category"], "field": g["field"],
                  "operator": g["operator"], "value": g["value"], "unit": g["unit"], "raw_text": g["raw_text"]}
                 for g in sorted(by.get(cid, []), key=lambda g: g["evidence_references"][0]["start_char"])]
        rows.append({"messages": [{"role": "system", "content": b.SYSTEM}, {"role": "user", "content": c["text"]},
                                  {"role": "assistant", "content": json.dumps({"conditions": conds}, ensure_ascii=False)}],
                     "metadata": {"notice_id": c["notice_id"], "chunk_id": cid, "condition_count": len(conds),
                                  "label_source": "GOLD_V2_REVIEWED", "format_version": b.FORMAT_VERSION}})
    _write_jsonl(OUT / "eval_goldv2_chunks.jsonl", rows)
    return {"file": "eval_goldv2_chunks.jsonl", "chunks": len(rows), "notices": len({r["metadata"]["notice_id"] for r in rows}),
            "conditions": sum(r["metadata"]["condition_count"] for r in rows)}


def score_eval(pred_file: Path) -> dict:
    """pred_file: 한 줄에 {"chunk_id", "output"(모델이 낸 JSON 글)}. 같은 청크가 여러 번이면 마지막 것."""
    import rescore_gold_v1_v2_llm as rl

    gl, chunks = _gold_v2()
    preds: dict[str, list[dict]] = {}
    bad_json = 0
    for r in _jsonl(pred_file):
        conds = _parse(r.get("output") or "")
        if conds is None:
            bad_json += 1
            conds = []
        c = chunks[r["chunk_id"]]
        got = [rl.to_pred({**x, "evidence_text": x.get("raw_text"),
                           "category": x.get("category") or x.get("field")}, c, k) for k, x in enumerate(conds)]
        preds.setdefault(c["notice_id"], []).extend(p for p in got if p)
    return {**rl.score(gl, preds), "bad_json": bad_json, "rows": len(_jsonl(pred_file))}


# ----------------------------------------------------------------------------- 합치기
def build() -> dict:
    train = _jsonl(BASE / "train_all.jsonl")
    test = _jsonl(BASE / "test.jsonl")
    ev = _jsonl(OUT / "eval_goldv2_chunks.jsonl")
    if not ev:
        raise SystemExit("먼저 eval-set을 만드세요")
    held_ids = {e["metadata"]["notice_id"] for e in test + ev}
    held_txt = {_norm_text(e["messages"][1]["content"]) for e in test + ev}
    seen = {_norm_text(e["messages"][1]["content"]) for e in train}

    def take(rows: list[dict], label: str) -> tuple[list[dict], list[dict], Counter]:
        exs, kept_rows, skip = [], [], Counter()
        for r in rows:
            t = _norm_text(r["source_text"])
            if r["notice_id"] in held_ids:
                skip["HELD_NOTICE"] += 1
            elif t in held_txt or any(t in h or h in t for h in held_txt if len(h) > 40 and len(t) > 40):
                skip["HELD_TEXT"] += 1
            elif t in seen:
                skip["DUPLICATE"] += 1
            else:
                seen.add(t)
                ex = b.example(r)
                ex["metadata"] |= {"label_source": label, "silver_set": r.get("_set")}
                exs.append(ex)
                kept_rows.append(r)
        return exs, kept_rows, skip

    old = [r | {"_set": d} for d in ("expansion_v1", "expansion_v2") for r in _jsonl(GS / d / "silver_filtered.jsonl")]
    new = [r | {"_set": "expansion_v3"} for r in _jsonl(GS / "expansion_v3" / "teacher_silver.jsonl")]
    old_ex, old_rows, old_skip = take(old, "SILVER_AI_ADJUDICATED_FILTERED")
    new_ex, new_rows, new_skip = take(new, "SILVER_TEACHER_VOTE")
    real = train + old_ex + new_ex

    import evaluate_conditions_v12 as v12

    gold, _ = v12.load_gold()
    train_ids = v12.split_ids("train24", gold)
    src = [r | {"_from": "GOLD"} for r in gold if r["notice_id"] in train_ids] + \
          [r | {"_from": "SILVER"} for r in old_rows + new_rows if r["gold_conditions"]]
    syn, syn_info = synth(src, int(len(real) * SYN_CAP))
    syn = [e for e in syn if _norm_text(e["messages"][1]["content"]) not in held_txt | seen]
    rows = real + syn
    _write_jsonl(OUT / "train_expanded.jsonl", rows)
    _write_jsonl(OUT / "test.jsonl", test)
    def as_rows(exs, key):
        return [{"source_text": e["messages"][1]["content"], "notice_id": key(e)} for e in exs]

    leak = b.contamination(as_rows(ev, lambda e: e["metadata"]["chunk_id"]) + as_rows(test, lambda e: e["metadata"]["notice_id"]),
                           as_rows(rows, lambda e: e["metadata"]["notice_id"].split("#")[0]))
    leak["notice_overlap"] = sorted(held_ids & {e["metadata"]["notice_id"].split("#")[0] for e in rows})
    leak["ok"] = leak["max_overlap"] < leak["threshold"] and not leak["notice_overlap"]
    man = {"made_by": "tools/sft_expand_v3.py build", "prompt_version": PROMPT_VERSION,
           "files": {"train_expanded.jsonl": len(rows), "test.jsonl": len(test), "eval_goldv2_chunks.jsonl": len(ev)},
           "train_parts": {"gold_train24": len(train), "old_silver_filtered": len(old_ex), "teacher_silver_v3": len(new_ex),
                           "synthetic": len(syn)},
           "negatives": sum(e["metadata"]["condition_count"] == 0 for e in rows),
           "skipped": {"old": dict(old_skip), "new": dict(new_skip)}, "synthetic": syn_info,
           "contamination_vs_eval_test": leak,
           "sha256": {n: hashlib.sha256((OUT / n).read_bytes()).hexdigest() for n in ("train_expanded.jsonl", "test.jsonl", "eval_goldv2_chunks.jsonl")},
           "note": "은 라벨·합성은 사람 검수 정답이 아니다. 학습에만 쓰고 평가(eval·test)에는 넣지 않는다(사용자 결정 2026-12-11, 팀 검토 전)"}
    (OUT / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return man


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("teach", "vote", "filter-old", "eval-set", "build", "score-eval"))
    ap.add_argument("--dir", type=Path, default=GS / "expansion_v3")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--pred", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "teach":
        out = teach(a.dir, a.repeat, a.workers)
    elif a.cmd == "vote":
        out = vote(a.dir)
    elif a.cmd == "filter-old":
        out = filter_old([GS / "expansion_v1", GS / "expansion_v2"])
    elif a.cmd == "eval-set":
        out = eval_set()
    elif a.cmd == "build":
        out = build()
    else:
        out = score_eval(a.pred)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
