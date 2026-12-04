"""CRAG 3단계 변동성: 같은 질문을 여러 번 돌려 검색·판정·응답이 얼마나 흔들리는지 잰다(2026-12-04, 강사 요청 2026-12-03).

단계
- 검색(retrieval): 첫 검색의 상위 k개 청크 id 목록. 실행 사이 Jaccard(평균·최소), 집합이 바뀐 질문 비율, 순위가 바뀐 질문 비율.
  실행마다 질의 임베딩 캐시를 비워 임베딩 API를 다시 부른다(같은 프로세스 캐시로 결과가 같아 보이는 것을 막는다).
- 판정(CRAG grade): 남긴 공고(kept) 집합이 바뀐 비율, 거절(NO_EVIDENCE) 여부가 바뀐 비율, v2는 청크별 라벨 일치율.
- 응답(answer): 모델이 쓴 답 글이 완전히 같은 비율, 인용 id 집합이 바뀐 비율, 길이 표준편차, difflib 비율·낱말 Jaccard.
- 자격 판정(3값): 규칙 평가기가 같은 프로필·공고 쌍에 같은 판정을 내는지(모델 없음). 해시 시드가 다른 별도 프로세스도 비교.

실행(저장소 루트, .env가 있는 곳에서. 결과는 --out-dir)
  python <이 파일> run --versions v1,v2 --split test --repeat 3 --raw <raw.json>
  python <이 파일> analyze --raw <raw.json> --out-dir <폴더>
  python <이 파일> bm25 --split test --repeat 5 --out <bm25.json>          # 모델·API 없이 BM25만 반복
  python <이 파일> verdict --pairs 50 --repeat 5 --out <verdict.json>      # 모델 없이 자격 판정 반복

DB(Aura·Supabase)는 쓰지 않는다. 정리층 파일과 로컬 벡터 색인만 읽는다. 키 값은 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import asyncio
import difflib
import itertools
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path.cwd()
TOP_K = 8
CITE = re.compile(r"\[([^\[\]\s]+#[^\[\]\s]+)\]")
WORD = re.compile(r"[0-9A-Za-z가-힣]+")


# ---------------------------------------------------------------- 순수 함수(오프라인 시험 대상)
def jaccard(a, b) -> float:
    a, b = set(a), set(b)
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def pairwise(xs: list, fn) -> list[float]:
    return [fn(x, y) for x, y in itertools.combinations(xs, 2)]


def text_ratio(a: str, b: str) -> float:
    return 1.0 if a == b else difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def token_jaccard(a: str, b: str) -> float:
    return jaccard(WORD.findall(CITE.sub(" ", a).lower()), WORD.findall(CITE.sub(" ", b).lower()))


def max_rank_shift(lists: list[list[str]]) -> int:
    """모든 실행에 함께 나온 id의 순위 차이 최댓값(0이면 공통 id 순서가 같다)."""
    common = set(lists[0]).intersection(*map(set, lists[1:])) if lists else set()
    return max((max(ls.index(i) for ls in lists) - min(ls.index(i) for ls in lists) for i in common), default=0)


def _stats(xs: list[float]) -> dict:
    return {"mean": round(statistics.mean(xs), 4), "min": round(min(xs), 4)} if xs else {"mean": None, "min": None}


def question_stats(runs: list[dict]) -> dict:
    """한 질문의 반복 실행(runs: 실행별 행) → 단계별 흔들림."""
    top = [r["top_chunks"][:TOP_K] for r in runs]
    tnot = [list(dict.fromkeys(c.split("#", 1)[0] for c in t)) for t in top]
    out = {"n_runs": len(runs),
           "retrieval": {"chunk_jaccard": _stats(pairwise(top, jaccard)), "notice_jaccard": _stats(pairwise(tnot, jaccard)),
                         "set_changed": len({frozenset(t) for t in top}) > 1, "order_changed": len({tuple(t) for t in top}) > 1,
                         "max_rank_shift": max_rank_shift(top), "mode": sorted({r.get("mode") or "" for r in runs})}}
    abst = [r.get("reason_code") == "NO_EVIDENCE" for r in runs]
    kept = [frozenset(r.get("kept", [])) for r in runs]
    g = {"abstain_flip": len(set(abst)) > 1, "abstain_count": sum(abst), "kept_changed": len(set(kept)) > 1,
         "kept_jaccard": _stats(pairwise(kept, jaccard)), "rewrite_flip": len({r.get("rewrites", 0) for r in runs}) > 1,
         "outcomes": [r.get("outcome") for r in runs]}
    labs = [{x["chunk_id"]: x["label"] for x in r.get("grades_first", [])} for r in runs]
    if all(labs):  # v2: 첫 판정의 청크별 라벨. 모든 실행에 같은 청크가 있을 때만 비교
        common = set(labs[0]).intersection(*map(set, labs[1:]))
        agree = [len({lb[c] for lb in labs}) == 1 for c in common]
        g["label_agreement"] = round(sum(agree) / len(agree), 4) if agree else None
        g["labels_changed_chunks"] = sum(not a for a in agree)
    out["grade"] = g
    ans = [r for r in runs if r.get("outcome") == "answered" and r.get("answer")]
    a = {"answered_runs": len(ans)}
    if len(ans) >= 2:
        texts = [r["answer"] for r in ans]
        cites = [frozenset(CITE.findall(t)) for t in texts]
        lens = [len(t) for t in texts]
        a.update(exact_same=len(set(texts)) == 1, cite_changed=len(set(cites)) > 1, cite_jaccard=_stats(pairwise(cites, jaccard)),
                 len_mean=round(statistics.mean(lens), 1), len_sd=round(statistics.pstdev(lens), 1),
                 difflib=_stats(pairwise(texts, text_ratio)), token_jaccard=_stats(pairwise(texts, token_jaccard)))
    out["answer"] = a
    return out


def summarize(per_q: dict[str, dict]) -> dict:
    """질문별 흔들림 → 단계별 요약. 비율은 질문 수 기준."""
    qs = list(per_q.values())
    n = len(qs) or 1
    share = lambda f: round(sum(bool(f(q)) for q in qs) / n, 4)  # noqa: E731
    mean_of = lambda f: round(statistics.mean(v), 4) if (v := [x for q in qs if (x := f(q)) is not None]) else None  # noqa: E731
    min_of = lambda f: round(min(v), 4) if (v := [x for q in qs if (x := f(q)) is not None]) else None  # noqa: E731
    ret = {"questions": len(qs), "chunk_jaccard_mean": mean_of(lambda q: q["retrieval"]["chunk_jaccard"]["mean"]),
           "chunk_jaccard_min": min_of(lambda q: q["retrieval"]["chunk_jaccard"]["min"]),
           "notice_jaccard_mean": mean_of(lambda q: q["retrieval"]["notice_jaccard"]["mean"]),
           "set_changed_share": share(lambda q: q["retrieval"]["set_changed"]),
           "order_changed_share": share(lambda q: q["retrieval"]["order_changed"]),
           "max_rank_shift": max((q["retrieval"]["max_rank_shift"] for q in qs), default=0)}
    grade = {"abstain_flip_share": share(lambda q: q["grade"]["abstain_flip"]),
             "abstain_flip_qids": sorted(k for k, q in per_q.items() if q["grade"]["abstain_flip"]),
             "kept_change_share": share(lambda q: q["grade"]["kept_changed"]),
             "kept_jaccard_mean": mean_of(lambda q: q["grade"]["kept_jaccard"]["mean"]),
             "rewrite_flip_share": share(lambda q: q["grade"]["rewrite_flip"]),
             "outcome_flip_share": share(lambda q: len(set(q["grade"]["outcomes"])) > 1),
             "label_agreement_mean": mean_of(lambda q: q["grade"].get("label_agreement"))}
    aq = [q for q in qs if q["answer"]["answered_runs"] >= 2]
    na = len(aq) or 1
    ans = {"questions_compared": len(aq),
           "exact_same_share": round(sum(q["answer"]["exact_same"] for q in aq) / na, 4) if aq else None,
           "cite_change_share": round(sum(q["answer"]["cite_changed"] for q in aq) / na, 4) if aq else None,
           "cite_jaccard_mean": round(statistics.mean(q["answer"]["cite_jaccard"]["mean"] for q in aq), 4) if aq else None,
           "len_sd_mean": round(statistics.mean(q["answer"]["len_sd"] for q in aq), 1) if aq else None,
           "len_cv_mean": round(statistics.mean(q["answer"]["len_sd"] / q["answer"]["len_mean"] for q in aq if q["answer"]["len_mean"]), 4) if aq else None,
           "difflib_mean": round(statistics.mean(q["answer"]["difflib"]["mean"] for q in aq), 4) if aq else None,
           "difflib_min": round(min(q["answer"]["difflib"]["min"] for q in aq), 4) if aq else None,
           "token_jaccard_mean": round(statistics.mean(q["answer"]["token_jaccard"]["mean"] for q in aq), 4) if aq else None,
           "token_jaccard_min": round(min(q["answer"]["token_jaccard"]["min"] for q in aq), 4) if aq else None}
    return {"retrieval": ret, "grade": grade, "answer": ans}


def instability(q: dict) -> float:
    """불안정 순위용 점수(클수록 흔들림). 거절 전환을 가장 무겁게 본다."""
    s = 2.0 * q["grade"]["abstain_flip"] + 1.0 * q["grade"]["kept_changed"] + (1 - (q["retrieval"]["chunk_jaccard"]["mean"] or 1))
    a = q["answer"]
    if a["answered_runs"] >= 2:
        s += (1 - a["difflib"]["mean"]) + 0.5 * a["cite_changed"]
    return round(s, 4)


def mean_sd(xs: list) -> dict:
    xs = [x for x in xs if x is not None]
    return {"mean": round(statistics.mean(xs), 4), "sd": round(statistics.pstdev(xs), 4), "runs": xs} if xs else {"mean": None, "sd": None, "runs": []}


# ---------------------------------------------------------------- 실행(모델·임베딩 호출)
def _paths():
    sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def build_env(versions: list[str]):
    _paths()
    os.environ.setdefault("LLM_ALLOW_EXTERNAL_ANSWER", "1")  # 배포 설정(allow_external_roles: [answer])과 같게
    import eval_crag as ec
    from silver_labels import load_key

    from agent.agents.notice_qa import build_notice_qa
    from agent.llm import load_router
    from agent.rag.dense import DenseIndex
    from agent.rag.embedder import EmbedConfig, Embedder
    from agent.rag.hybrid import HybridRetriever
    from tools.graphrag.engine import Engine

    eng = Engine()
    key = load_key()
    cfg = EmbedConfig("https://api.openai.com/v1", "text-embedding-3-small", key, 512, ROOT / "data" / "index")
    dense = DenseIndex.load(cfg.index_path)
    emb = Embedder(cfg) if key and dense is not None else None
    counter = {"embed_calls": 0}
    if emb is not None:
        inner = emb.embed

        def counted(texts):
            counter["embed_calls"] += 1
            return inner(texts)
        emb.embed = counted
    retr = HybridRetriever(eng.chunks, eng.bm25, dense, emb)
    router = ec.CountingRouter(load_router())
    meta = lambda nid: eng.by_id.get(nid)  # noqa: E731
    open_ids = lambda: {n["notice_id"] for n in eng.notices if eng.is_open(n)}  # noqa: E731
    graphs = {v: build_notice_qa(retr, router, meta, open_ids, crag=v) for v in versions}
    return ec, eng, retr, router, graphs, counter


async def collect(graph, question: str) -> dict:
    from agent.agents.notice_qa import run_qa

    retrievals, grades, answer, full, done, banners = [], [], "", "", {}, []
    async for ev in run_qa(graph, {"question": question}):
        k = ev.get("type")
        if k == "retrieval":
            retrievals.append({"mode": ev.get("mode"), "rewritten": ev.get("rewritten"), "query": ev.get("query"),
                               "chunks": [c["chunk_id"] for c in ev.get("chunks", [])]})
        elif k == "grade":
            grades.append(ev.get("labels", []))
        elif k == "token":
            full += ev.get("text", "")
            if ev.get("source") != "template":
                answer += ev.get("text", "")
        elif k == "banner":
            banners.append(ev.get("code"))
        elif k == "done":
            done = ev
    first = retrievals[0] if retrievals else {"chunks": [], "mode": None}
    return {"top_chunks": first["chunks"], "mode": first["mode"], "retrievals": retrievals, "rewrites": max(0, len(retrievals) - 1),
            "grades_first": grades[0] if grades else [], "grades_all": grades,
            "retrieved": list(dict.fromkeys(c.split("#", 1)[0] for r in retrievals for c in r["chunks"])),
            "kept": list(dict.fromkeys(done.get("notice_ids", []))), "context": done.get("context", []),
            "outcome": done.get("outcome"), "reason_code": done.get("reason_code"), "provider": done.get("provider"),
            "cited": done.get("cited", []), "answer": answer.strip(), "full_text_len": len(full), "banners": banners}


async def run_all(a) -> dict:
    versions = [v.strip() for v in a.versions.split(",") if v.strip()]
    ec, eng, retr, router, graphs, counter = build_env(versions)
    split = json.loads(ec.SPLIT_FILE.read_text(encoding="utf-8"))
    ids = set(split[a.split]) if a.split != "all" else set(split["dev"] + split["test"])
    queries = [q for q in ec.load_jsonl(ec.EVAL_DIR / "queries.jsonl") if q["qid"] in ids][: a.limit or None]
    rows = []
    llm_total = 0
    for rep in range(a.repeat):
        retr._qcache.clear()  # 실행마다 질의 임베딩을 새로 받는다(같은 실행 안의 v1·v2는 같은 벡터를 쓴다)
        for v in versions:
            for q in queries:
                router.reset()
                t = time.perf_counter()
                try:
                    res = await collect(graphs[v], q["query"])
                    err = None
                except Exception as e:  # noqa: BLE001 - 한 질문 실패로 전체를 멈추지 않는다
                    res, err = {"top_chunks": [], "kept": [], "retrieved": [], "outcome": "error"}, type(e).__name__
                dt = time.perf_counter() - t
                llm_total += router.calls
                rows.append({"rep": rep, "version": v, "qid": q["qid"], "kind": q["kind"], "query": q["query"], **res, "error": err,
                             "seconds": round(dt, 3), "llm_calls": router.calls, "tokens_in": router.tokens_in,
                             "tokens_out": router.tokens_out, "by_role": dict(router.by_role)})
                print(f"rep{rep} {v} {q['qid']} {res.get('outcome')!s:<9} kept={len(res.get('kept', []))} calls={router.calls} "
                      f"llm_total={llm_total} embed={counter['embed_calls']} {dt:.1f}s", flush=True)
                if llm_total > a.max_calls:
                    break
            if llm_total > a.max_calls:
                break
        if llm_total > a.max_calls:  # 상한을 넘으면 끝나지 않은 반복은 버리고 끝난 반복만 남긴다
            print(f"모델 호출 상한 {a.max_calls}을 넘어 반복 {rep}을 버리고 멈춘다", flush=True)
            rows = [r for r in rows if r["rep"] < rep]
            done_reps = rep
            break
    else:
        done_reps = a.repeat
    from agent.agents import notice_qa as nq
    return {"date": time.strftime("%Y-%m-%d %H:%M"), "split": a.split, "repeat": done_reps, "repeat_requested": a.repeat, "versions": versions,
            "retrieval_mode": "hybrid" if retr.dense_ready else "bm25", "top_k": TOP_K, "grade_votes": nq.GRADE_VOTES,
            "prompt_version": nq.PROMPT_VERSION, "data_snapshot": (ROOT / "data/cleaned/LATEST").read_text(encoding="utf-8").strip(),
            "llm_calls_total": llm_total, "embed_calls_total": counter["embed_calls"],
            "tokens_in_total": sum(r["tokens_in"] for r in rows), "tokens_out_total": sum(r["tokens_out"] for r in rows), "rows": rows}


def analyze(raw: dict, out_dir: Path) -> dict:
    _paths()
    import eval_crag as ec

    qrels = ec.load_qrels()
    eng = None
    chunk_text = {}
    try:
        from tools.graphrag.engine import Engine
        eng = Engine()
        titles = {n["notice_id"]: n.get("title") or "" for n in eng.notices}
        chunk_text = {c["chunk_id"]: titles.get(c["notice_id"], "") + "\n" + c.get("text", "") for c in eng.chunks}
    except Exception as e:  # noqa: BLE001
        print(f"[analyze] 원문을 못 읽어 숫자 근거 지표는 비운다: {type(e).__name__}")
    out = {"meta": {k: v for k, v in raw.items() if k != "rows"}, "versions": {}}
    table = []
    for v in raw["versions"]:
        vr = [r for r in raw["rows"] if r["version"] == v]
        by_q: dict[str, list] = {}
        for r in sorted(vr, key=lambda r: r["rep"]):
            by_q.setdefault(r["qid"], []).append(r)
        per_q = {q: question_stats(rs) for q, rs in by_q.items()}
        for q, s in per_q.items():
            s["instability"] = instability(s)
            s["kind"] = by_q[q][0]["kind"]
        runs = []
        for rep in range(raw["repeat"]):
            rr = [r for r in vr if r["rep"] == rep]
            m = ec.score(rr, qrels)
            ans = ec.answer_score(rr, qrels, chunk_text) if chunk_text else {}
            runs.append({"evidence_f1": m["evidence"]["f1"], "evidence_precision": m["evidence"]["precision"],
                         "evidence_recall": m["evidence"]["recall"], "abstain_f1": m["abstain"]["f1"],
                         **{k: ans.get(k) for k in ("answered_share", "held_share", "degraded_share", "cited_sentence_share",
                                                     "citation_relevant_share", "numeric_supported_share", "guarantee_phrases")},
                         "llm_calls": sum(r["llm_calls"] for r in rr), "errors": sum(bool(r.get("error")) for r in rr),
                         "latency_p50_s": round(statistics.median(r["seconds"] for r in rr), 2)})
        metrics = {k: mean_sd([x[k] for x in runs]) for k in runs[0]} if runs else {}
        worst = sorted(per_q.items(), key=lambda kv: -kv[1]["instability"])[:5]
        out["versions"][v] = {"summary": summarize(per_q), "run_metrics": metrics,
                              "top5_unstable": [{"qid": q, "query": by_q[q][0]["query"], "kind": s["kind"], "instability": s["instability"],
                                                 "outcomes": s["grade"]["outcomes"], "abstain_flip": s["grade"]["abstain_flip"],
                                                 "kept_changed": s["grade"]["kept_changed"], "rewrite_flip": s["grade"]["rewrite_flip"],
                                                 "label_agreement": s["grade"].get("label_agreement"),
                                                 "retrieval_jaccard": s["retrieval"]["chunk_jaccard"]["mean"],
                                                 "answer_difflib": (s["answer"].get("difflib") or {}).get("mean"),
                                                 "cite_changed": s["answer"].get("cite_changed")} for q, s in worst],
                              "per_question": per_q}
        for q, s in per_q.items():
            a = s["answer"]
            table.append({"version": v, "qid": q, "kind": s["kind"], "query": by_q[q][0]["query"],
                          "ret_jaccard_mean": s["retrieval"]["chunk_jaccard"]["mean"], "ret_set_changed": s["retrieval"]["set_changed"],
                          "ret_order_changed": s["retrieval"]["order_changed"], "outcomes": "/".join(map(str, s["grade"]["outcomes"])),
                          "abstain_flip": s["grade"]["abstain_flip"], "kept_changed": s["grade"]["kept_changed"],
                          "kept_jaccard_mean": s["grade"]["kept_jaccard"]["mean"], "rewrite_flip": s["grade"]["rewrite_flip"],
                          "label_agreement": s["grade"].get("label_agreement"), "answered_runs": a["answered_runs"],
                          "answer_exact_same": a.get("exact_same"), "cite_changed": a.get("cite_changed"), "len_sd": a.get("len_sd"),
                          "difflib_mean": (a.get("difflib") or {}).get("mean"), "token_jaccard_mean": (a.get("token_jaccard") or {}).get("mean"),
                          "instability": s["instability"]})
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps({k: v for k, v in out.items()}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    import csv
    with (out_dir / "per_question.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
    return out


def bm25_repeat(split_name: str, repeat: int) -> dict:
    """모델·임베딩 없이 BM25 상위 k를 같은 프로세스·다른 프로세스에서 반복해 같은지 본다."""
    _paths()
    import eval_crag as ec
    from tools.graphrag.engine import Engine

    eng = Engine()
    split = json.loads(ec.SPLIT_FILE.read_text(encoding="utf-8"))
    ids = set(split[split_name]) if split_name != "all" else set(split["dev"] + split["test"])
    queries = [q for q in ec.load_jsonl(ec.EVAL_DIR / "queries.jsonl") if q["qid"] in ids]
    allowed = {n["notice_id"] for n in eng.notices if eng.is_open(n)}
    res = {q["qid"]: [[c["chunk_id"] for _, c in eng.bm25.search(q["query"], allowed, top=TOP_K)] for _ in range(repeat)] for q in queries}
    return {"top_k": TOP_K, "repeat": repeat, "tops": res}


def verdict_pairs(n_pairs: int, seed: int = 20261204):
    import random

    _paths()
    from tools.graphrag.engine import Engine
    from tools.graphrag.evaluator import Profile

    eng = Engine()
    rng = random.Random(seed)
    regions = sorted(r for r, x in eng.rg.nodes.items() if x.get("level") in ("SIDO", "SIGUNGU"))
    notices = sorted((n for n in eng.notices if eng.is_open(n)), key=lambda n: n["notice_id"])
    from tools.graphrag.evaluator import evaluate_notice

    # 후보 쌍을 넉넉히 만들고 3값 판정별로 고르게 뽑는다(무작위만 쓰면 대부분 NEEDS_CHECK라 전환을 볼 수 없다)
    pool: dict[str, list] = {}
    for _ in range(n_pairs * 60):
        prof = Profile(region=rng.choice(regions + [None]), business_age_years=rng.choice([None, 0.5, 1, 2.8, 3, 5, 8, 12, 20]),
                       pre_founder=rng.choice([None, True, False]), founder_age=rng.choice([None, 18, 30, 45]),
                       applicant_type=rng.choice([None, "일반인", "일반기업"]))
        n = rng.choice(notices)
        pool.setdefault(evaluate_notice(n, prof, eng.rg, today=eng.reference_date)["verdict"], []).append((n, prof))
    pairs, kinds = [], sorted(pool)
    while len(pairs) < n_pairs and any(pool.values()):
        for k in kinds:
            if pool[k] and len(pairs) < n_pairs:
                pairs.append(pool[k].pop(0))
    return eng, pairs


def verdict_once(n_pairs: int, repeat: int) -> dict:
    _paths()
    from tools.graphrag.evaluator import evaluate_notice

    eng, pairs = verdict_pairs(n_pairs)
    today = eng.reference_date
    reps = []
    for _ in range(repeat):
        rows = []
        for n, prof in pairs:
            r = evaluate_notice(n, prof, eng.rg, today=today)
            rows.append({"notice_id": n["notice_id"], "verdict": r["verdict"],
                         "conds": [[c.cond_id, c.status] for c in r["conditions"]], "reasons": len(r.get("reasons") or [])})
        reps.append(rows)
    return {"reference_date": today.isoformat(), "reps": reps}


def verdict_check(n_pairs: int, repeat: int) -> dict:
    inproc = verdict_once(n_pairs, repeat)["reps"]
    other = []
    for hs in ("1", "777"):  # 해시 시드가 다른 별도 프로세스(집합 순회 순서가 바뀌어도 같은지)
        env = {**os.environ, "PYTHONHASHSEED": hs}
        p = subprocess.run([sys.executable, __file__, "verdict-once", "--pairs", str(n_pairs), "--repeat", "1"],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", check=True)
        other.append(json.loads(p.stdout.strip().splitlines()[-1])["reps"][0])
    allreps = inproc + other
    base = allreps[0]
    v_flip = sum(len({rep[i]["verdict"] for rep in allreps}) > 1 for i in range(len(base)))
    c_flip = sum(len({json.dumps(rep[i]["conds"]) for rep in allreps}) > 1 for i in range(len(base)))
    from collections import Counter
    dist = Counter(r["verdict"] for r in base)
    return {"pairs": len(base), "in_process_repeats": repeat, "separate_processes": len(other), "total_runs": len(allreps),
            "verdict_flip_pairs": v_flip, "verdict_flip_rate": round(v_flip / len(base), 4),
            "condition_status_flip_pairs": c_flip, "verdict_distribution": dict(dist),
            "distinct_notices": len({r["notice_id"] for r in base})}


def main(argv: list[str] | None = None) -> None:
    global ROOT
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=None, help="저장소 루트(.env·data가 있는 곳). 기본 현재 폴더")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--versions", default="v1,v2")
    r.add_argument("--split", default="test", choices=["dev", "test", "all"])
    r.add_argument("--repeat", type=int, default=3)
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--max-calls", type=int, default=300, help="모델 호출 상한(넘으면 멈춤)")
    r.add_argument("--raw", required=True)
    an = sub.add_parser("analyze")
    an.add_argument("--raw", required=True)
    an.add_argument("--out-dir", required=True)
    b = sub.add_parser("bm25")
    b.add_argument("--split", default="test")
    b.add_argument("--repeat", type=int, default=5)
    b.add_argument("--out", required=True)
    vd = sub.add_parser("verdict")
    vd.add_argument("--pairs", type=int, default=50)
    vd.add_argument("--repeat", type=int, default=5)
    vd.add_argument("--out", required=True)
    vo = sub.add_parser("verdict-once")
    vo.add_argument("--pairs", type=int, default=50)
    vo.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args(argv)
    if a.root:
        ROOT = Path(a.root).resolve()
        os.chdir(ROOT)
    if a.cmd == "run":
        out = asyncio.run(run_all(a))
        Path(a.raw).parent.mkdir(parents=True, exist_ok=True)
        Path(a.raw).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: out[k] for k in ("llm_calls_total", "embed_calls_total", "retrieval_mode")}, ensure_ascii=False))
    elif a.cmd == "analyze":
        res = analyze(json.loads(Path(a.raw).read_text(encoding="utf-8")), Path(a.out_dir))
        print(json.dumps({v: x["summary"] for v, x in res["versions"].items()}, ensure_ascii=False, indent=1))
    elif a.cmd == "bm25":
        res = bm25_repeat(a.split, a.repeat)
        tops = res["tops"]
        changed = sorted(q for q, xs in tops.items() if len({tuple(x) for x in xs}) > 1)
        res.update(questions=len(tops), changed_qids=changed, changed_share=round(len(changed) / (len(tops) or 1), 4))
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: res[k] for k in ("questions", "repeat", "changed_share", "changed_qids")}, ensure_ascii=False))
    elif a.cmd == "verdict":
        res = verdict_check(a.pairs, a.repeat)
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False))
    elif a.cmd == "verdict-once":
        print(json.dumps(verdict_once(a.pairs, a.repeat), ensure_ascii=False))


if __name__ == "__main__":
    main()
