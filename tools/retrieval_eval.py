"""검색 평가셋 v1: 질의 → 후보 풀 → LLM 두 번 판정 → 사람 확인 시트 → qrels → bm25/dense/rrf 평가 + 서비스 지표.

참고 저장소(SKN32-FINAL-1TEAM data-collection)의 방식을 우리 구조에 맞게 옮겼다. 사용자 결정(2026-11-29, 팀 검토 전).

- 질의: 일반 질의(분야별)와 부정 질의(맞는 공고가 없도록 만든 질의). 작성자 Claude, 기준일 AS_OF
- 후보 풀: 질의마다 BM25 상위 20 ∪ 벡터 상위 20 공고(모집 중 공고, 구조 필터 없음). 자르지 않는다
- 판정: 판사 모델(gpt-6-luna)이 후보 순서를 바꿔 두 번(A/B) 본다. 주제 관련성만(자격 요건은 보지 않는다)
  2 = 질의 주제를 직접 다룬다, 1 = 일부 관련, 0 = 무관, null = 판단 불가. 이유 한 줄
- 합치기: A와 B가 같으면 그 값(llm_agree), 다르면 null이고 사람 확인 큐로 간다. 사람 값이 있으면 사람 값이 이긴다
- 사람 확인: 질의·공고만 보여 주는 블라인드 시트 150쌍(불일치 먼저, 나머지는 층화 무작위). 판정값·검색기 이름은 숨긴다
- 평가: 판정이 없는 쌍(unjudged)은 0이 아니라 뺀다(순위 목록에서 지운 뒤 잰다). 대신 상위 k에 판정 없는 비율을 같이 적는다
  Recall@5·P@5(관련 = 1 이상), Recall@5 엄격(= 2), nDCG@10(이득 2^rel-1), 부정 질의 오탐률(일반 질의 95%를 남기는 점수 문턱에서)
- 서비스 지표: 프로필 × 일반 질의에서 구조 필터 없이 뽑은 상위 10 중 '자격 없음(NOT_ELIGIBLE)' 비율과 필터를 켠 뒤(engine.query) 비율

사용
  python tools/retrieval_eval.py pool                 # 질의·후보 풀(벡터 질의 임베딩에 OPEN_API 사용)
  python tools/retrieval_eval.py judge [--workers 6]  # A/B 판정(외부 API, 토큰·비용 기록)
  python tools/retrieval_eval.py sheet                # 사람 확인 시트·불일치 큐
  python tools/retrieval_eval.py qrels                # 합치기·일치도
  python tools/retrieval_eval.py evaluate             # bm25/dense/rrf 평가(RERANKER_MODEL이 있으면 rrf+rerank도)
  python tools/retrieval_eval.py rrf-grid             # RRF 가중치(w_bm25·w_dense ∈ 0.5/1/2)·k(10/60) 격자, nDCG@10·Recall@5로 고른다
  python tools/retrieval_eval.py ineligible           # 서비스 지표
  python tools/retrieval_eval.py nomatch              # '맞는 공고 없음' 문턱(개발 48 + 보류 24 질의)
  python tools/retrieval_eval.py claude               # 다른 Claude의 블라인드 판정과 LLM 판정 비교(사람 아님)

qrels 보강(v1.1, 2026-11-30 사용자 결정·팀 검토 전): v1 판정은 그대로 두고, 데이터(예: kordoc 첨부 텍스트)가 바뀌어 새로 올라온
공고–질의 쌍만 같은 판사·같은 A/B 방식으로 판정해 더한다. v1 폴더는 건드리지 않는다.
  python tools/retrieval_eval.py augment-pool --tag kordoc   # 지금 정리층·색인에서 bm25·dense 상위 20 ∪ rrf 상위 10 중 v1에 없는 쌍
  python tools/retrieval_eval.py augment-judge                # 새 쌍만 A/B 판정(외부 API)
  python tools/retrieval_eval.py augment-qrels                # v1 qrels + 새 판정 → v1_1/qrels.jsonl, 불일치 큐
  RETRIEVAL_QRELS_DIR=data/eval/retrieval/v1_1 python tools/retrieval_eval.py evaluate   # 보강 qrels로 평가
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
if __package__:
    from .retrieval_artifacts import commit_sha, file_identity
else:
    from retrieval_artifacts import commit_sha, file_identity

OUT = ROOT / "data/eval/retrieval/v1"
AS_OF = "2026-11-29"
POOL_K = 20
JUDGE_MODEL = "gpt-6-luna"
SUMMARY_CHARS = 300
SHEET_N = 150
OUT_AUG = ROOT / "data/eval/retrieval/v1_1"
AUG_RRF_K = 10  # 서비스 검색(rrf) 상위 10은 판정 없는 공고가 없게 풀에 넣는다
EMBED = {"base_url": "https://api.openai.com/v1", "model": "text-embedding-3-small", "dim": 512}

# (id, 질의, 분야). 부정 질의는 지원사업 공고에 맞는 답이 없도록 만들었다(판정 결과로 확인한다)
QUERIES = [
    ("Q01", "예비창업자 사업화 자금 지원", "창업"), ("Q02", "창업 3년 이내 초기창업기업 지원사업", "창업"),
    ("Q03", "청년 창업 공간 입주 모집", "공간"), ("Q04", "기술개발 R&D 과제 지원", "R&D"),
    ("Q05", "수출 바우처 해외 마케팅 지원", "수출"), ("Q06", "해외 전시회 참가 지원", "수출"),
    ("Q07", "온라인 판로 개척 쇼핑몰 입점 지원", "판로"), ("Q08", "소상공인 경영 개선 컨설팅", "소상공인"),
    ("Q09", "스마트공장 구축 지원", "제조"), ("Q10", "중소기업 정책자금 융자", "금융"),
    ("Q11", "특허 출원 지식재산권 지원", "IP"), ("Q12", "제품 디자인 개발 지원", "디자인"),
    ("Q13", "투자 유치 IR 데모데이 참가 기업 모집", "투자"), ("Q14", "창업 멘토링 액셀러레이팅 프로그램", "보육"),
    ("Q15", "인공지능 AI 기업 지원", "AI"), ("Q16", "바이오 헬스케어 기업 육성", "바이오"),
    ("Q17", "친환경 탄소중립 기업 지원", "환경"), ("Q18", "콘텐츠 게임 제작 지원", "콘텐츠"),
    ("Q19", "농식품 가공 기업 지원", "농식품"), ("Q20", "사회적기업 육성 지원", "사회적경제"),
    ("Q21", "여성기업 지원사업", "여성"), ("Q22", "장애인기업 지원", "장애인"),
    ("Q23", "고용 장려금 신규 채용 인건비 지원", "고용"), ("Q24", "직원 교육 훈련 지원", "교육"),
    ("Q25", "디지털 전환 클라우드 도입 지원", "디지털"), ("Q26", "인증 획득 시험 인증 비용 지원", "인증"),
    ("Q27", "시제품 제작 지원", "제작"), ("Q28", "관광 기업 육성 공모", "관광"),
    ("Q29", "수산 해양 기업 지원", "해양"), ("Q30", "재창업 재도전 지원", "재창업"),
    ("Q31", "대학생 창업 동아리 지원", "창업"), ("Q32", "글로벌 진출 해외 법인 설립 지원", "수출"),
    ("Q33", "전통시장 상인 지원", "소상공인"), ("Q34", "뿌리산업 제조 혁신 지원", "제조"),
    ("Q35", "로컬 크리에이터 지역 기반 창업", "지역"), ("Q36", "공공기관 구매 연계 판로 지원", "판로"),
    ("Q37", "에너지 효율 설비 교체 지원", "환경"), ("Q38", "중장년 신중년 창업 지원", "창업"),
    ("Q39", "팁스 TIPS 연계 지원", "투자"), ("Q40", "물류 배송비 지원", "판로"),
    ("N01", "반려견 미용 자격증 무료 강좌", "부정"), ("N02", "개인 주택담보대출 금리 인하", "부정"),
    ("N03", "우주 관광 여행 경비 지원", "부정"), ("N04", "대학 입시 논술 과외 지원", "부정"),
    ("N05", "복권 당첨금 세금 감면", "부정"), ("N06", "아파트 층간소음 분쟁 조정 신청", "부정"),
    ("N07", "운전면허 시험 일정 안내", "부정"), ("N08", "개인 해외여행 항공권 할인", "부정"),
]

# '맞는 공고 없음' 문턱을 고른 뒤 한 번만 재는 보류 질의(H 일반, X 부정). 문턱 고를 때는 보지 않았다
HOLDOUT = [
    ("H01", "창업기업 사무실 임대료 지원"), ("H02", "중소기업 수출 물류비 지원"), ("H03", "청년 일자리 채용 지원금"),
    ("H04", "기업 홈페이지 제작 지원"), ("H05", "제조기업 공정 자동화 지원"), ("H06", "해외 바이어 상담회 참가기업 모집"),
    ("H07", "소상공인 온라인 마케팅 교육"), ("H08", "벤처기업 기술 보증 지원"), ("H09", "지역 특산품 브랜드 개발 지원"),
    ("H10", "창업 경진대회 참가자 모집"), ("H11", "기업 연구소 연구인력 인건비 지원"), ("H12", "친환경 포장재 개발 지원"),
    ("X01", "고양이 분양 입양 상담"), ("X02", "개인 스마트폰 요금 할인"), ("X03", "결혼식장 예약 할인 이벤트"),
    ("X04", "중학생 영어 캠프 참가비 지원"), ("X05", "개인 치과 임플란트 비용 지원"), ("X06", "프로야구 시즌권 할인 판매"),
    ("X07", "해외 유학생 비자 연장 안내"), ("X08", "가정용 정수기 렌탈 할인"), ("X09", "주식 투자 수익률 높이는 법"),
    ("X10", "등산 동호회 회원 모집"), ("X11", "개인 이사 비용 지원"), ("X12", "웨딩 드레스 대여"),
]

JUDGE_SYSTEM = """너는 정부·공공 지원사업 검색 평가의 판정자다. 질의와 후보 공고(제목·요약)를 보고 '주제 관련성'만 판정한다.
- 2: 공고가 질의 주제를 직접 다룬다(질의가 찾는 바로 그 지원)
- 1: 일부 관련(주제가 겹치지만 핵심이 다르거나 여러 지원 중 하나로 들어 있음)
- 0: 무관
- null: 제목·요약만으로 판단할 수 없음
신청 자격(업력·지역·나이)이 맞는지는 보지 않는다. 요약에 없는 내용을 추측하지 않는다.
JSON으로만 답한다: {"judgments": [{"id": "c1", "rel": 0|1|2|null, "reason": "한 줄"}]}. 모든 후보를 빠짐없이 판정한다."""


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _write_jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


# ---------- 검색기 ----------

def notice_rank(hits: list[tuple[float, dict]], k: int) -> list[tuple[str, float]]:
    """청크 결과 → 공고 순위(공고마다 가장 좋은 청크 점수). 앞에서부터 k개."""
    out, seen = [], set()
    for s, c in hits:
        if c["notice_id"] not in seen:
            seen.add(c["notice_id"])
            out.append((c["notice_id"], float(s)))
            if len(out) == k:
                break
    return out


class Retrievers:
    """bm25 / dense / rrf를 같은 모집 중 공고 범위에서 돌린다."""

    def __init__(self, engine, key: str | None):
        from agent.rag.dense import DenseIndex
        from agent.rag.embedder import EmbedConfig, Embedder
        from agent.rag.hybrid import HybridRetriever

        self.e = engine
        self.open = {n["notice_id"] for n in engine.notices if engine.is_open(n)}
        cfg = EmbedConfig(EMBED["base_url"], EMBED["model"], key, EMBED["dim"], index_dir())
        dense = DenseIndex.load(cfg.index_path)
        self.hybrid = HybridRetriever(engine.chunks, engine.bm25, dense, Embedder(cfg) if key and dense is not None else None)
        self.by_chunk = {c["chunk_id"]: c for c in engine.chunks}
        self.last_execution: dict = {}
        from agent.rag.rerank import from_env as reranker_from_env
        self.reranker = reranker_from_env()  # RERANKER_MODEL이 없거나 로컬 모델이 없으면 None(내려받지 않는다)

    def bm25(self, q: str, allowed: set[str] | None = None, top: int = 200):
        self.last_execution = {"search_mode": "bm25", "fallback_status": "not_applicable"}
        return self.e.bm25.search(q, allowed if allowed is not None else self.open, top=top)

    def dense(self, q: str, allowed: set[str] | None = None, top: int = 200):
        if not self.hybrid.dense_ready:
            self.last_execution = {"search_mode": "unavailable", "fallback_status": "dense_unavailable"}
            return []
        qv = self.hybrid._qvec(q)
        if qv is None:
            self.last_execution = {"search_mode": "unavailable", "fallback_status": "query_embedding_unavailable"}
            return []
        self.last_execution = {"search_mode": "dense", "fallback_status": "none"}
        ok_ids = allowed if allowed is not None else self.open
        res = self.hybrid.dense.search(qv, lambda cid: (c := self.by_chunk.get(cid)) is not None and c["notice_id"] in ok_ids, top=top)
        return [(s, self.by_chunk[cid]) for cid, s in res]

    def rrf(self, q: str, allowed: set[str] | None = None, top: int = 200):
        result = self.hybrid.search_detailed(q, allowed if allowed is not None else self.open, top=top)
        mode = result.get("mode", "unobserved")
        self.last_execution = {"search_mode": mode,
                               "fallback_status": "bm25_fallback" if mode == "bm25" else "none",
                               "dense_error": result.get("dense_error"),
                               "graph_applied": result.get("graph_applied", False)}
        return [(h["score"], h["chunk"]) for h in result.get("hits", [])]

    def rrf_rerank(self, q: str, allowed: set[str] | None = None, top: int = 200):
        """rrf 상위 RERANK_POOL 청크를 리랭커로 다시 정렬한 뒤, 그 아래는 rrf 순서 그대로 잇는다. 리랭커가 없으면 rrf와 같다."""
        from agent.rag.rerank import RERANK_POOL, rerank_hits
        result = self.hybrid.search_detailed(q, allowed if allowed is not None else self.open, top)
        hits = result["hits"]
        mode = result.get("mode", "unobserved")
        if self.reranker is None:
            self.last_execution = {"search_mode": mode,
                                   "fallback_status": "bm25_fallback" if mode == "bm25" else "none",
                                   "reranker_status": "not_configured"}
            return [(h["score"], h["chunk"]) for h in hits]
        head = rerank_hits(self.reranker, q, hits[:RERANK_POOL], RERANK_POOL)
        rerank_status = "scored" if head and all("rerank" in row for row in head) else ("fallback" if head else "empty_pool")
        self.last_execution = {"search_mode": mode,
                               "fallback_status": "bm25_fallback" if mode == "bm25" else "none",
                               "reranker_status": rerank_status}
        # 공고 순위는 점수가 아니라 순서로 만든다(notice_rank). 점수 자리에는 순위 역수를 둔다
        return [(1.0 / (i + 1), h["chunk"]) for i, h in enumerate(head + hits[RERANK_POOL:])]


def index_dir() -> Path:
    """벡터 색인 폴더. RAG_INDEX_DIR가 있으면 그것(추출본별 색인을 따로 두고 비교할 때), 없으면 data/index."""
    return Path(os.environ["RAG_INDEX_DIR"]) if os.environ.get("RAG_INDEX_DIR") else ROOT / "data/index"


def qrels_dir() -> Path:
    """평가에 쓸 qrels 폴더. RETRIEVAL_QRELS_DIR가 있으면 그것(보강 v1_1 등), 없으면 v1."""
    return Path(os.environ["RETRIEVAL_QRELS_DIR"]) if os.environ.get("RETRIEVAL_QRELS_DIR") else OUT


def summaries() -> dict[str, dict]:
    from graphrag import cleaned
    d = cleaned.CLEANED / (cleaned.CLEANED / "LATEST").read_text().strip()
    out = {}
    for r in cleaned._jsonl(d / "notices.jsonl"):
        text = " ".join((r.get("body_text") or r.get("support_text") or r.get("eligibility_text") or "").split())
        out[r["notice_id"]] = {"title": r["title"], "summary": text[:SUMMARY_CHARS]}
    return out


# ---------- 1. 질의·풀 ----------

def build_pool(rt: Retrievers) -> list[dict]:
    rows = []
    for qid, q, area in QUERIES:
        bm = notice_rank(rt.bm25(q), POOL_K)
        dn = notice_rank(rt.dense(q), POOL_K)
        merged: dict[str, dict] = {}
        for name, lst in (("bm25", bm), ("dense", dn)):
            for rank, (nid, _) in enumerate(lst, 1):
                merged.setdefault(nid, {"qid": qid, "notice_id": nid, "rank_bm25": None, "rank_dense": None})[f"rank_{name}"] = rank
        rows += merged.values()
    return rows


def cmd_pool(a) -> int:
    from graphrag.engine import Engine
    from silver_labels import load_key
    rt = Retrievers(Engine(), load_key())
    if not rt.hybrid.dense_ready:
        print("벡터 색인이나 OPEN_API 키가 없어 dense 풀을 만들 수 없다", file=sys.stderr)
        return 1
    _write_jsonl(OUT / "queries.jsonl", [{"qid": i, "query": q, "area": ar, "kind": "negative" if i.startswith("N") else "normal",
                                          "as_of_date": AS_OF, "author": "Claude(사용자 결정 2026-11-29, 팀 검토 전)"} for i, q, ar in QUERIES])
    pool = build_pool(rt)
    _write_jsonl(OUT / "pool.jsonl", pool)
    per = Counter(r["qid"] for r in pool)
    print(f"질의 {len(QUERIES)}, 후보 쌍 {len(pool)}(질의당 {min(per.values())}~{max(per.values())})")
    return 0


# ---------- 2. 판정 ----------

class Judge:
    url = "https://api.openai.com/v1/chat/completions"

    def __init__(self, key: str, model: str = JUDGE_MODEL):
        self._key, self.model = key, model

    def __repr__(self) -> str:
        return f"Judge(model={self.model!r})"

    def complete(self, messages: list[dict]) -> tuple[str, dict]:
        body = {"model": self.model, "messages": messages, "max_completion_tokens": 8000, "response_format": {"type": "json_object"}}
        for attempt in range(4):
            req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"})
            try:
                with urllib.request.urlopen(req, timeout=300) as r:  # noqa: S310 (고정 주소)
                    js = json.loads(r.read())
                    return js["choices"][0]["message"]["content"] or "", js.get("usage") or {}
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503) and attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"판사 모델 HTTP {exc.code}") from None
            except (urllib.error.URLError, TimeoutError):
                if attempt < 3:
                    time.sleep(5)
                    continue
                raise
        raise RuntimeError("판사 모델 응답 없음")


def judge_messages(query: str, cands: list[tuple[str, dict]]) -> list[dict]:
    lines = [f"[{cid}] 제목: {s['title']}\n요약: {s['summary'] or '(없음)'}" for cid, s in cands]
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": f"질의: {query}\n\n후보 {len(cands)}건\n\n" + "\n\n".join(lines)}]


def parse_judgments(text: str, ids: list[str]) -> dict[str, dict]:
    """판사 응답 → {후보 id: {rel, reason}}. 값이 0/1/2/null이 아니거나 없는 후보는 빠진다(검사 탈락)."""
    try:
        js = json.loads(text)
    except json.JSONDecodeError:
        return {}
    out = {}
    for j in js.get("judgments") or []:
        cid, rel = j.get("id"), j.get("rel")
        if cid in ids and cid not in out and (rel is None or rel in (0, 1, 2)):
            out[cid] = {"rel": rel, "reason": str(j.get("reason") or "")[:200]}
    return out


def judge_one(client, qid: str, query: str, nids: list[str], summ: dict, pass_id: str) -> dict:
    order = list(nids)
    random.Random(f"{qid}-{pass_id}").shuffle(order)  # A/B는 후보 순서가 다르다
    if pass_id == "B":
        order.reverse()
    cands = [(f"c{i}", summ.get(n, {"title": n, "summary": ""})) for i, n in enumerate(order, 1)]
    t0 = time.perf_counter()
    text, usage = client.complete(judge_messages(query, cands))
    got = parse_judgments(text, [c for c, _ in cands])
    rows = [{"qid": qid, "notice_id": n, "pass": pass_id, **got[f"c{i}"]} for i, n in enumerate(order, 1) if f"c{i}" in got]
    return {"qid": qid, "pass": pass_id, "model": getattr(client, "model", "?"), "rows": rows, "asked": len(order),
            "dropped": len(order) - len(rows), "usage": {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")},
            "seconds": round(time.perf_counter() - t0, 1)}


def cmd_judge(a) -> int:
    from silver_labels import load_key
    key = load_key()
    if not key:
        print("OPEN_API 키가 없다", file=sys.stderr)
        return 1
    client, summ = Judge(key, a.model), summaries()
    pool = _jsonl(OUT / "pool.jsonl")
    by_q = defaultdict(list)
    for r in pool:
        by_q[r["qid"]].append(r["notice_id"])
    qtext = {r["qid"]: r["query"] for r in _jsonl(OUT / "queries.jsonl")}
    log_p = OUT / "judge_log.jsonl"
    done = {(r["qid"], r["pass"]) for r in _jsonl(log_p) if r.get("dropped", 1) < r.get("asked", 0)}
    jobs = [(q, p) for q in by_q for p in ("A", "B") if (q, p) not in done]
    print(f"판정할 묶음 {len(jobs)}(이미 끝난 {len(done)})", flush=True)
    log = [r for r in _jsonl(log_p) if (r["qid"], r["pass"]) in done]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(judge_one, client, q, qtext[q], by_q[q], summ, p) for q, p in jobs]
        for f in futs:
            try:
                r = f.result()
            except Exception as exc:  # noqa: BLE001 — 한 묶음 실패는 기록하고 다음에 다시 돈다
                print("실패:", exc, flush=True)
                continue
            log.append(r)
            print(f"{r['qid']}/{r['pass']}: {len(r['rows'])}/{r['asked']} ({r['seconds']}s)", flush=True)
            _write_jsonl(log_p, log)
    _write_jsonl(log_p, log)
    return 0


# ---------- 3. 합치기·시트 ----------

def merge_llm(log: list[dict]) -> dict[tuple[str, str], dict]:
    """A/B 판정 → 쌍별 {a, b, llm(같을 때만), reasons}."""
    pairs: dict[tuple[str, str], dict] = {}
    for r in log:
        for j in r["rows"]:
            p = pairs.setdefault((j["qid"], j["notice_id"]), {"a": "missing", "b": "missing", "reason_a": "", "reason_b": ""})
            k = j["pass"].lower()
            p[k], p[f"reason_{k}"] = j["rel"], j["reason"]
    for p in pairs.values():
        p["llm"] = p["a"] if p["a"] == p["b"] and p["a"] in (0, 1, 2) else None
    return pairs


def kappa(x: list, y: list) -> float | None:
    """코헨 카파(범주 0/1/2)."""
    n = len(x)
    if not n:
        return None
    po = sum(a == b for a, b in zip(x, y)) / n
    cx, cy = Counter(x), Counter(y)
    pe = sum(cx[k] * cy[k] for k in set(cx) | set(cy)) / (n * n)
    return round((po - pe) / (1 - pe), 4) if pe < 1 else None


def human_labels(path: Path | None = None) -> dict[tuple[str, str], int]:
    """채운 블라인드 시트(human_sheet.csv의 label 열)와 키 파일을 합친다. 빈칸은 없는 것으로 본다."""
    path = path or OUT / "human_sheet.csv"
    key = {r["pair_id"]: (r["qid"], r["notice_id"]) for r in _jsonl(OUT / "human_sheet_key.jsonl")}
    out = {}
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                v = (row.get("label") or "").strip()
                if v in ("0", "1", "2") and row["pair_id"] in key:
                    out[key[row["pair_id"]]] = int(v)
    return out


def cmd_sheet(a) -> int:
    pairs = merge_llm(_jsonl(OUT / "judge_log.jsonl"))
    summ = summaries()
    qtext = {r["qid"]: r["query"] for r in _jsonl(OUT / "queries.jsonl")}
    rng = random.Random(20261129)
    dis = [k for k, p in pairs.items() if p["llm"] is None]
    agree = defaultdict(list)
    for k, p in pairs.items():
        if p["llm"] is not None:
            agree[p["llm"]].append(k)
    rng.shuffle(dis)
    pick = dis[: SHEET_N // 2]
    rest = SHEET_N - len(pick)
    for lvl in (2, 1, 0):  # 층화: 남은 자리를 판정값별로 고르게
        rng.shuffle(agree[lvl])
        pick += agree[lvl][: rest // 3 + (1 if lvl == 2 else 0) * (rest % 3)]
    rng.shuffle(pick)
    key = [{"pair_id": f"P{i:03d}", "qid": q, "notice_id": n} for i, (q, n) in enumerate(pick, 1)]
    with (OUT / "human_sheet.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pair_id", "query", "title", "summary", "label", "memo"])
        for k in key:
            s = summ.get(k["notice_id"], {})
            w.writerow([k["pair_id"], qtext[k["qid"]], s.get("title", ""), s.get("summary", ""), "", ""])
    _write_jsonl(OUT / "human_sheet_key.jsonl", key)
    with (OUT / "review_queue.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["qid", "query", "notice_id", "title", "a", "reason_a", "b", "reason_b", "label", "memo"])
        for q, n in sorted(dis):
            p = pairs[(q, n)]
            w.writerow([q, qtext[q], n, summ.get(n, {}).get("title", ""), p["a"], p["reason_a"], p["b"], p["reason_b"], "", ""])
    print(f"블라인드 시트 {len(key)}쌍(불일치 {min(len(dis), SHEET_N // 2)}), 불일치 큐 {len(dis)}쌍")
    return 0


def build_qrels(pairs: dict, human: dict) -> tuple[list[dict], dict]:
    rows = []
    for (q, n), p in sorted(pairs.items()):
        if (q, n) in human:
            rel, src = human[(q, n)], "human"
        elif p["llm"] is not None:
            rel, src = p["llm"], "llm_agree"
        else:
            rel, src = None, "unresolved"
        rows.append({"qid": q, "notice_id": n, "rel": rel, "source": src, "llm_a": p["a"], "llm_b": p["b"]})
    both = [(p["a"], p["b"]) for p in pairs.values() if p["a"] in (0, 1, 2) and p["b"] in (0, 1, 2)]
    hv = [(human[k], pairs[k]["llm"]) for k in human if k in pairs and pairs[k]["llm"] is not None]
    stats = {"pairs": len(pairs), "llm_both_valid": len(both),
             "llm_ab_agreement": round(sum(a == b for a, b in both) / len(both), 4) if both else None,
             "llm_ab_kappa": kappa([a for a, _ in both], [b for _, b in both]),
             "human_labels": len(human),
             "human_vs_llm_agree_n": len(hv),
             "human_vs_llm_agreement": round(sum(h == x for h, x in hv) / len(hv), 4) if hv else None,
             "human_vs_llm_kappa": kappa([h for h, _ in hv], [x for _, x in hv]) if hv else None,
             "qrels_by_source": dict(Counter(r["source"] for r in rows)),
             "rel_distribution": {str(k): v for k, v in sorted(Counter(r["rel"] for r in rows).items(), key=lambda x: str(x[0]))}}
    return rows, stats


def cmd_qrels(a) -> int:
    log = _jsonl(OUT / "judge_log.jsonl")
    rows, stats = build_qrels(merge_llm(log), human_labels())
    asked = sum(r["asked"] for r in log)
    dropped = sum(r["dropped"] for r in log)
    tok_in = sum(r["usage"].get("prompt_tokens") or 0 for r in log)
    tok_out = sum(r["usage"].get("completion_tokens") or 0 for r in log)
    stats["judge"] = {"model": JUDGE_MODEL, "calls": len(log), "pairs_asked": asked, "dropped_by_check": dropped,
                      "prompt_tokens": tok_in, "completion_tokens": tok_out,
                      "cost_usd": round(tok_in / 1e6 * a.price_in + tok_out / 1e6 * a.price_out, 4) if a.price_in is not None else None,
                      "price_note": "단가 미확인: 토큰만 적는다" if a.price_in is None else f"입력 ${a.price_in}/1M, 출력 ${a.price_out}/1M"}
    _write_jsonl(OUT / "qrels.jsonl", rows)
    _write_json(OUT / "qrels_stats.json", {"measured_at": date.today().isoformat(), **stats})
    print(json.dumps(stats, ensure_ascii=False))
    return 0


# ---------- 4. 평가 ----------

def metrics(ranked: list[str], qrel: dict[str, int | None], k5: int = 5, k10: int = 10) -> dict:
    """판정 없는 공고(qrel에 없거나 None)는 순위에서 뺀 뒤 잰다."""
    raw10 = ranked[:k10]
    unjudged10 = sum(1 for n in raw10 if qrel.get(n) is None) / max(1, len(raw10))
    cond = [n for n in ranked if qrel.get(n) is not None]
    rel = {n: r for n, r in qrel.items() if r is not None}
    n_rel = sum(1 for r in rel.values() if r >= 1)
    n_rel2 = sum(1 for r in rel.values() if r == 2)
    top5 = cond[:k5]
    dcg = sum((2 ** rel[n] - 1) / math.log2(i + 2) for i, n in enumerate(cond[:k10]))
    ideal = sorted(rel.values(), reverse=True)[:k10]
    idcg = sum((2 ** r - 1) / math.log2(i + 2) for i, r in enumerate(ideal))
    return {"recall@5": (sum(1 for n in top5 if rel[n] >= 1) / n_rel) if n_rel else None,
            "recall@5_strict": (sum(1 for n in top5 if rel[n] == 2) / n_rel2) if n_rel2 else None,
            "p@5": sum(1 for n in top5 if rel[n] >= 1) / k5,
            "ndcg@10": (dcg / idcg) if idcg > 0 else None,
            "unjudged@10": unjudged10,
            "top5_has_relevant": any(rel[n] >= 1 for n in top5)}


def _mean(xs: list) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def neg_false_hit(normal_top1: list[float], neg_top1: list[float], keep: float = 0.95) -> dict:
    """일반 질의 95%가 넘는 점수 문턱에서 부정 질의가 결과를 내는 비율(낮을수록 좋다)."""
    if not normal_top1 or not neg_top1:
        return {"threshold": None, "neg_false_hit_rate": None}
    s = sorted(normal_top1)
    t = s[int(math.floor((1 - keep) * len(s)))]
    return {"threshold": round(t, 4), "neg_false_hit_rate": round(sum(x >= t for x in neg_top1) / len(neg_top1), 4)}


def evaluate(rt, methods: list[str] | None = None) -> tuple[dict, list[dict]]:
    """bm25/dense/rrf(+리랭커가 있으면 rrf+rerank)를 같은 qrels로 잰다. (요약, 질의별 지표)
    질의별 지표는 MLflow에서 run끼리 질의 단위로 비교할 때 쓴다."""
    if methods is None:
        methods = ["bm25", "dense", "rrf"] + (["rrf+rerank"] if getattr(rt, "reranker", None) is not None else [])
    qrels = defaultdict(dict)
    qd = qrels_dir()
    for r in _jsonl(qd / "qrels.jsonl"):
        qrels[r["qid"]][r["notice_id"]] = r["rel"]
    queries = _jsonl(OUT / "queries.jsonl")
    qpath = qd.resolve().relative_to(ROOT.resolve()).as_posix() if qd.resolve().is_relative_to(ROOT.resolve()) else str(qd)
    hybrid = getattr(rt, "hybrid", None)
    dense_ready = bool(getattr(hybrid, "dense_ready", False))
    run_metadata = {
        "commit_sha": commit_sha(ROOT),
        "evaluation_path": "retrieval_eval",
        "query_ids": [row["qid"] for row in queries],
        "query_set": file_identity(OUT / "queries.jsonl", ROOT),
        "qrels": file_identity(qd / "qrels.jsonl", ROOT),
        "as_of_date": AS_OF,
        "candidate_pool": POOL_K,
        "top_k": 50,
        "search_modes": {"bm25": "bm25", "dense": "dense" if dense_ready else "unavailable",
                         "rrf": "hybrid" if dense_ready else "bm25_fallback"},
        "fallback": {"dense_ready": dense_ready, "hybrid_fallback_possible": not dense_ready,
                     "rrf_actual_per_query": "captured in observed_execution"},
        "rrf": {"k": getattr(hybrid, "k", None), "w_bm25": getattr(hybrid, "w_bm25", None),
                "w_dense": getattr(hybrid, "w_dense", None),
                "status": "observed" if hybrid and all(getattr(hybrid, key, None) is not None
                                                          for key in ("k", "w_bm25", "w_dense")) else "unobserved"},
        "embedding_model": {"value": getattr(getattr(getattr(hybrid, "embedder", None), "config", None), "model", None),
                            "status": "observed" if getattr(getattr(getattr(hybrid, "embedder", None), "config", None), "model", None) else "unobserved"},
        "graph_boost": {"enabled": bool(getattr(hybrid, "graph_boost", None)),
                        "weight": getattr(getattr(hybrid, "graph_boost", None), "weight", None),
                        "status": "observed" if hybrid is not None else "unobserved"},
        "reranker": {"configured": getattr(rt, "reranker", None) is not None,
                     "model": getattr(getattr(rt, "reranker", None), "name", None),
                     "model_status": "observed" if getattr(getattr(rt, "reranker", None), "name", None) else "unobserved",
                     "pool": 30 if getattr(rt, "reranker", None) is not None else None,
                     "artifact_sha256": None, "artifact_hash_status": "unobserved"},
        "index_snapshot": file_identity(index_dir() / "meta.json", ROOT),
    }
    out = {"measured_at": date.today().isoformat(), "as_of_date": AS_OF, "qrels": f"{qpath}/qrels.jsonl",
           "note": "판정 없는 쌍은 0으로 보지 않고 순위에서 뺐다. 정답 풀은 bm25·dense 상위 20에서 만들어 rrf 상위에 판정 없는 공고가 있을 수 있다",
           "methods": {}, "run_metadata": run_metadata}
    per_case: list[dict] = []
    execution_counts: dict[str, Counter] = defaultdict(Counter)
    fallback_by_method: dict[str, list[str]] = defaultdict(list)
    for name in methods:
        fn = getattr(rt, name.replace("+", "_"))
        per, n_top1, g_top1, neg_rel = [], [], [], []
        for qr in queries:
            rt.last_execution = {}
            ranked = notice_rank(fn(qr["query"]), 50)
            execution = dict(getattr(rt, "last_execution", {}))
            if not execution:
                execution = {"search_mode": name, "fallback_status": "unobserved"}
            execution_counts[name][execution.get("search_mode", "unobserved")] += 1
            if execution.get("fallback_status") not in (None, "none", "not_applicable"):
                fallback_by_method[name].append(qr["qid"])
            ids = [n for n, _ in ranked]
            top1 = ranked[0][1] if ranked else 0.0
            m = metrics(ids, qrels[qr["qid"]])
            per_case.append({"method": name, "qid": qr["qid"], "kind": qr["kind"], "top1_score": round(top1, 4), "top10": ids[:10],
                             "top10_candidates": [{"notice_id": nid, "rank": rank, "score": round(score, 6)}
                                                  for rank, (nid, score) in enumerate(ranked[:10], 1)],
                             "candidate_score_kind": "synthetic_rank_score" if name == "rrf+rerank" else "method_output_score",
                             "reranker_scores_status": "unobserved_in_this_artifact" if name == "rrf+rerank" else "not_applicable",
                             **execution,
                             **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()}})
            if qr["kind"] == "normal":
                per.append(m)
                n_top1.append(top1)
            else:
                g_top1.append(top1)
                neg_rel.append(m["top5_has_relevant"])
        out["methods"][name] = {"normal_queries": len(per), **{k: _mean([m[k] for m in per]) for k in ("recall@5", "recall@5_strict", "p@5", "ndcg@10", "unjudged@10")},
                                "negative_queries": len(g_top1), "neg_top5_has_relevant_share": _mean([float(x) for x in neg_rel]),
                                **neg_false_hit(n_top1, g_top1)}
        print(name, json.dumps(out["methods"][name], ensure_ascii=False), flush=True)
    run_metadata["observed_execution"] = {
        name: {"actual_modes": dict(counts), "fallback_qids": fallback_by_method.get(name, [])}
        for name, counts in execution_counts.items()
    }
    return out, per_case


def cmd_evaluate(a) -> int:
    from graphrag.engine import Engine
    from silver_labels import load_key
    out, per_case = evaluate(Retrievers(Engine(), load_key()))
    _write_json(Path(a.out) if a.out else ROOT / f"data/eval/retrieval_eval_v1_{date.today():%Y%m%d}.json", out)
    if a.details_out:
        _write_jsonl(Path(a.details_out), per_case)
    return 0


GRID_W = (0.5, 1.0, 2.0)
GRID_K = (10, 60)


def rrf_grid(rt, weights=GRID_W, ks=GRID_K) -> dict:
    """RRF 가중치·k 격자를 같은 qrels로 잰다(질의 임베딩은 검색기 캐시를 같이 써서 질의당 한 번만 부른다).
    고르는 기준: nDCG@10이 가장 높은 조합, 같으면 Recall@5. 기준선(1:1, k=60)과의 차이를 같이 적는다."""
    h = rt.hybrid
    old = (h.k, h.w_bm25, h.w_dense)
    rows = []
    try:
        for k in ks:
            for wb in weights:
                for wd in weights:
                    h.k, h.w_bm25, h.w_dense = k, wb, wd
                    res, _ = evaluate(rt, ["rrf"])
                    m = res["methods"]["rrf"]
                    rows.append({"k": k, "w_bm25": wb, "w_dense": wd, **{x: m[x] for x in ("ndcg@10", "recall@5", "recall@5_strict", "p@5",
                                                                                         "unjudged@10", "neg_false_hit_rate")}})
    finally:
        h.k, h.w_bm25, h.w_dense = old
    base = next(r for r in rows if (r["k"], r["w_bm25"], r["w_dense"]) == (60, 1.0, 1.0))
    best = max(rows, key=lambda r: ((r["ndcg@10"] or 0), (r["recall@5"] or 0)))
    # 같은 비율(예: 2:2와 1:1)은 k만 같으면 순위가 같다. 표에는 그대로 둔다
    return {"rows": rows, "baseline": base, "best": best,
            "delta_best_vs_baseline": {x: round((best[x] or 0) - (base[x] or 0), 4) for x in ("ndcg@10", "recall@5", "recall@5_strict")}}


def cmd_rrf_grid(a) -> int:
    from graphrag.engine import Engine
    from silver_labels import load_key
    rt = Retrievers(Engine(), load_key())
    if not rt.hybrid.dense_ready:
        print("벡터 색인이나 OPEN_API 키가 없어 rrf를 잴 수 없다", file=sys.stderr)
        return 1
    qd = qrels_dir()
    out = {"measured_at": date.today().isoformat(), "qrels": str(qd), "index": str(index_dir()),
           "note": "일반 질의 40개 평균. 판정 없는 쌍은 순위에서 뺐다(evaluate와 같다)", **rrf_grid(rt)}
    for r in out["rows"]:
        print(json.dumps(r, ensure_ascii=False), flush=True)
    print("best", json.dumps(out["best"], ensure_ascii=False), "delta", json.dumps(out["delta_best_vs_baseline"]))
    _write_json(Path(a.out) if a.out else ROOT / f"data/eval/rrf_grid_{date.today():%Y%m%d}.json", out)
    return 0


# ---------- 5. 서비스 지표 ----------

def cmd_ineligible(a) -> int:
    from graphrag import rule_options_impact as ri
    from graphrag.engine import Engine
    from graphrag.evaluator import NEEDS_CHECK, NOT_ELIGIBLE
    from silver_labels import load_key
    e = Engine()
    rt = Retrievers(e, load_key())
    profiles = list(ri.named_profiles(e).items()) + [(f"random{i}", p) for i, p in enumerate(ri.random_profiles(e, n=a.profiles))]
    queries = [(i, q) for i, q, _ in QUERIES if not i.startswith("N")]
    out = {"measured_at": date.today().isoformat(), "profiles": len(profiles), "queries": len(queries), "top": 10, "methods": {}}
    for name in ("bm25", "rrf"):
        fn = getattr(rt, name)
        unfiltered = {i: [n for n, _ in notice_rank(fn(q), 10)] for i, q in queries}
        c = Counter()
        for _, prof in profiles:
            verdict = {r["notice_id"]: r["verdict"] for r in e.evaluate_all(prof)}
            for i, q in queries:
                for n in unfiltered[i]:
                    c["off_total"] += 1
                    c["off_not_eligible"] += verdict.get(n) == NOT_ELIGIBLE
                    c["off_needs_check"] += verdict.get(n) == NEEDS_CHECK
                res = e.query(prof, q, top=10, search=fn)["results"]
                for r in res:
                    c["on_total"] += 1
                    c["on_not_eligible"] += r["verdict"] == NOT_ELIGIBLE
                    c["on_needs_check"] += r["verdict"] == NEEDS_CHECK
        out["methods"][name] = {"filter_off": {"top10_pairs": c["off_total"], "not_eligible_share": round(c["off_not_eligible"] / c["off_total"], 4),
                                               "needs_check_share": round(c["off_needs_check"] / c["off_total"], 4)},
                                "filter_on": {"top10_pairs": c["on_total"], "not_eligible_share": round(c["on_not_eligible"] / max(1, c["on_total"]), 4),
                                              "needs_check_share": round(c["on_needs_check"] / max(1, c["on_total"]), 4)}}
        print(name, json.dumps(out["methods"][name], ensure_ascii=False), flush=True)
    _write_json(ROOT / f"data/eval/ineligible_topk_{date.today():%Y%m%d}.json", out)
    return 0


def nomatch_rates(rows: list[dict]) -> dict:
    """rows: [{kind: normal|negative, no_match: bool}] → 일반 질의를 잘못 비운 비율, 부정 질의를 거른 비율."""
    nor = [r["no_match"] for r in rows if r["kind"] == "normal"]
    neg = [r["no_match"] for r in rows if r["kind"] == "negative"]
    return {"normal": len(nor), "normal_blocked": sum(nor), "negative": len(neg), "negative_blocked": sum(neg),
            "normal_blocked_rate": round(sum(nor) / len(nor), 4) if nor else None,
            "negative_false_hit_rate": round(1 - sum(neg) / len(neg), 4) if neg else None}


def cmd_nomatch(a) -> int:
    from graphrag import no_match
    from graphrag.engine import Engine
    from silver_labels import load_key
    rt = Retrievers(Engine(), load_key())
    sets = {"development": [(i, q, "negative" if i.startswith("N") else "normal") for i, q, _ in QUERIES],
            "holdout": [(i, q, "negative" if i.startswith("X") else "normal") for i, q in HOLDOUT]}
    out = {"measured_at": date.today().isoformat(), "rule": {"coverage_min_hybrid": no_match.COV_MIN_HYBRID, "dense_min": no_match.DENSE_MIN,
                                                               "coverage_min_bm25_only": no_match.COV_MIN_BM25},
           "note": "문턱은 development만 보고 골랐다. holdout은 그 뒤 한 번 쟀다. 대상은 모집 중 공고 전체(구조 필터 없음)", "sets": {}}
    for name, qs in sets.items():
        rows = []
        for i, q, kind in qs:
            s = rt.hybrid.match_signals(q, rt.open)
            rows.append({"qid": i, "query": q, "kind": kind, **s, "no_match_bm25_only": no_match.decide(s["coverage"], None)})
        out["sets"][name] = {"hybrid": nomatch_rates(rows),
                             "bm25_only": nomatch_rates([{**r, "no_match": r["no_match_bm25_only"]} for r in rows]), "queries": rows}
        print(name, json.dumps({k: out["sets"][name][k] for k in ("hybrid", "bm25_only")}, ensure_ascii=False))
    _write_json(ROOT / f"data/eval/no_match_{date.today():%Y%m%d}.json", out)
    return 0


# ---------- 6. qrels 보강(v1.1) ----------

def new_pairs(rt, known: set[tuple[str, str]], tag: str) -> list[dict]:
    """지금 검색기로 bm25·dense 상위 POOL_K ∪ rrf 상위 AUG_RRF_K를 뽑아 known에 없는 쌍만 돌려준다."""
    rows = []
    for qid, q, _ in QUERIES:
        ranks: dict[str, dict] = {}
        for name, k in (("bm25", POOL_K), ("dense", POOL_K), ("rrf", AUG_RRF_K)):
            for rank, (nid, _) in enumerate(notice_rank(getattr(rt, name)(q), k), 1):
                ranks.setdefault(nid, {})[f"rank_{name}"] = rank
        rows += [{"qid": qid, "notice_id": nid, "found_by": tag, **r} for nid, r in ranks.items() if (qid, nid) not in known]
    return rows


def cmd_augment_pool(a) -> int:
    from graphrag.engine import Engine
    from silver_labels import load_key
    rt = Retrievers(Engine(), load_key())
    if not rt.hybrid.dense_ready:
        print("벡터 색인이나 OPEN_API 키가 없다", file=sys.stderr)
        return 1
    pool_p = OUT_AUG / "pool_new.jsonl"
    have = _jsonl(pool_p)
    known = {(r["qid"], r["notice_id"]) for r in _jsonl(OUT / "pool.jsonl")} | {(r["qid"], r["notice_id"]) for r in have}
    add = new_pairs(rt, known, a.tag)
    _write_jsonl(pool_p, have + add)
    print(f"[{a.tag}] 새 쌍 {len(add)}(누적 {len(have) + len(add)}), 질의 {len({r['qid'] for r in add})}")
    return 0


def cmd_augment_judge(a) -> int:
    from silver_labels import load_key
    key = load_key()
    if not key:
        print("OPEN_API 키가 없다", file=sys.stderr)
        return 1
    client, summ = Judge(key, a.model), summaries()
    by_q = defaultdict(list)
    for r in _jsonl(OUT_AUG / "pool_new.jsonl"):
        by_q[r["qid"]].append(r["notice_id"])
    qtext = {r["qid"]: r["query"] for r in _jsonl(OUT / "queries.jsonl")}
    log_p = OUT_AUG / "judge_log.jsonl"
    log = _jsonl(log_p)
    judged = {(j["qid"], j["notice_id"], j["pass"]) for r in log for j in r["rows"]}
    jobs = []
    for q, nids in by_q.items():
        for pz in ("A", "B"):
            todo = [n for n in nids if (q, n, pz) not in judged]
            if todo:
                jobs.append((q, pz, todo))
    print(f"판정할 묶음 {len(jobs)}, 쌍 {sum(len(t) for *_, t in jobs)}", flush=True)
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(judge_one, client, q, qtext[q], todo, summ, pz) for q, pz, todo in jobs]
        for f in futs:
            try:
                r = f.result()
            except Exception as exc:  # noqa: BLE001 — 한 묶음 실패는 기록하고 다음에 다시 돈다
                print("실패:", exc, flush=True)
                continue
            log.append(r)
            print(f"{r['qid']}/{r['pass']}: {len(r['rows'])}/{r['asked']} ({r['seconds']}s)", flush=True)
            _write_jsonl(log_p, log)
    _write_jsonl(log_p, log)
    return 0


def augment_qrels(v1_rows: list[dict], new_log: list[dict], human: dict) -> tuple[list[dict], dict]:
    """v1 qrels는 그대로 두고 새 판정 쌍을 더한다(v1에 이미 있는 쌍은 새 판정으로 바꾸지 않는다)."""
    have = {(r["qid"], r["notice_id"]) for r in v1_rows}
    pairs = {k: v for k, v in merge_llm(new_log).items() if k not in have}
    add, st = build_qrels(pairs, human)
    for r in add:
        r["added_in"] = "v1.1"
    rows = sorted(v1_rows + add, key=lambda r: (r["qid"], r["notice_id"]))
    stats = {"pairs_v1": len(v1_rows), "pairs_added": len(add), "pairs": len(rows), "added": st,
             "rel_distribution": {str(k): v for k, v in sorted(Counter(r["rel"] for r in rows).items(), key=lambda x: str(x[0]))}}
    return rows, stats


def cmd_augment_qrels(a) -> int:
    log = _jsonl(OUT_AUG / "judge_log.jsonl")
    human_p = OUT_AUG / "human_labels.csv"  # 불일치 큐를 사람이 채우면(qid·notice_id·label) 그 값이 이긴다
    human = {}
    if human_p.exists():
        with human_p.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if (row.get("label") or "").strip() in ("0", "1", "2"):
                    human[(row["qid"], row["notice_id"])] = int(row["label"])
    rows, stats = augment_qrels(_jsonl(OUT / "qrels.jsonl"), log, human)
    stats["judge"] = {"model": JUDGE_MODEL, "calls": len(log), "pairs_asked": sum(r["asked"] for r in log),
                      "dropped_by_check": sum(r["dropped"] for r in log),
                      "prompt_tokens": sum(r["usage"].get("prompt_tokens") or 0 for r in log),
                      "completion_tokens": sum(r["usage"].get("completion_tokens") or 0 for r in log)}
    stats["found_by"] = dict(Counter(r["found_by"] for r in _jsonl(OUT_AUG / "pool_new.jsonl")))
    _write_jsonl(OUT_AUG / "qrels.jsonl", rows)
    _write_json(OUT_AUG / "qrels_stats.json", {"measured_at": date.today().isoformat(), "base": "data/eval/retrieval/v1/qrels.jsonl", **stats})
    summ = summaries()
    qtext = {r["qid"]: r["query"] for r in _jsonl(OUT / "queries.jsonl")}
    pend = [r for r in rows if r.get("added_in") and r["source"] == "unresolved"]
    with (OUT_AUG / "review_queue.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["qid", "query", "notice_id", "title", "a", "b", "label", "memo"])
        for r in pend:
            w.writerow([r["qid"], qtext[r["qid"]], r["notice_id"], summ.get(r["notice_id"], {}).get("title", ""), r["llm_a"], r["llm_b"], "", ""])
    print(json.dumps(stats, ensure_ascii=False))
    return 0


SHEET_COLS = ["qid", "query", "notice_id", "title", "summary", "a", "reason_a", "b", "reason_b", "label", "memo"]


def augment_sheet_rows(pending: list[dict], pairs: dict, summ: dict, qtext: dict) -> list[dict]:
    """판정이 엇갈린 쌍 → 사람이 채울 시트 행(두 판정의 이유와 공고 요약을 같이 보여 준다)."""
    out = []
    for r in pending:
        k = (r["qid"], r["notice_id"])
        p, s = pairs.get(k, {}), summ.get(r["notice_id"], {})
        out.append({"qid": r["qid"], "query": qtext.get(r["qid"], ""), "notice_id": r["notice_id"], "title": s.get("title", ""),
                    "summary": s.get("summary", ""), "a": p.get("a", ""), "reason_a": p.get("reason_a", ""),
                    "b": p.get("b", ""), "reason_b": p.get("reason_b", ""), "label": "", "memo": ""})
    return out


def cmd_augment_sheet(a) -> int:
    """엇갈린 쌍을 사람이 채울 human_labels.csv로 만든다. 이미 있으면 사람이 쓴 값을 지키려고 덮어쓰지 않는다(--force로만)."""
    dst = OUT_AUG / "human_labels.csv"
    if dst.exists() and not a.force:
        print(f"{dst.relative_to(ROOT)}가 이미 있다. 사람이 채운 값을 지키려고 그대로 둔다(--force로 새로 만든다).")
        return 1
    pending = [r for r in _jsonl(OUT_AUG / "qrels.jsonl") if r.get("added_in") and r["source"] == "unresolved"]
    qtext = {r["qid"]: r["query"] for r in _jsonl(OUT / "queries.jsonl")}
    rows = augment_sheet_rows(pending, merge_llm(_jsonl(OUT_AUG / "judge_log.jsonl")), summaries(), qtext)
    with dst.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SHEET_COLS)
        w.writeheader()
        w.writerows(rows)
    print(f"검수 시트 {len(rows)}쌍 → {dst.relative_to(ROOT)}")
    return 0


def cmd_claude(a) -> int:
    """다른 Claude 에이전트가 블라인드 시트를 따로 판정한 값(claude_sheet_labels.csv)과 LLM 판정의 일치도. 사람 판정이 아니다."""
    key = {r["pair_id"]: (r["qid"], r["notice_id"]) for r in _jsonl(OUT / "human_sheet_key.jsonl")}
    with (OUT / "claude_sheet_labels.csv").open(encoding="utf-8-sig", newline="") as f:
        cl = {key[r["pair_id"]]: int(r["label"]) for r in csv.DictReader(f) if r["label"].strip() in ("0", "1", "2")}
    pairs = merge_llm(_jsonl(OUT / "judge_log.jsonl"))
    agree = [(cl[k], pairs[k]["llm"]) for k in cl if pairs[k]["llm"] is not None]
    dis = [k for k in cl if pairs[k]["llm"] is None]
    side = Counter()
    for k in dis:
        p = pairs[k]
        side["A와 같음" if cl[k] == p["a"] else "B와 같음" if cl[k] == p["b"] else "둘 다 다름"] += 1
    bin_ = [(int(x >= 1), int(y >= 1)) for x, y in agree]
    out = {"measured_at": date.today().isoformat(), "judge": "Claude(블라인드, 사람 아님)", "labeled": len(cl), "sheet": len(key),
           "on_llm_agreed_pairs": {"n": len(agree), "agreement": round(sum(x == y for x, y in agree) / len(agree), 4),
                                   "kappa": kappa([x for x, _ in agree], [y for _, y in agree]),
                                   "binary_agreement_rel_ge1": round(sum(x == y for x, y in bin_) / len(bin_), 4),
                                   "confusion_claude_vs_llm": {f"{x}-{y}": n for (x, y), n in sorted(Counter(agree).items())}},
           "on_llm_disagreed_pairs": {"n": len(dis), **dict(side)},
           "note": "사람 판정을 대신하지 않는다. qrels에는 넣지 않았다"}
    _write_json(OUT / "claude_vs_llm.json", out)
    print(json.dumps(out, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pool")
    j = sub.add_parser("judge")
    j.add_argument("--workers", type=int, default=6)
    j.add_argument("--model", default=JUDGE_MODEL)
    sub.add_parser("sheet")
    q = sub.add_parser("qrels")
    q.add_argument("--price-in", type=float, default=None, help="입력 1M 토큰당 달러")
    q.add_argument("--price-out", type=float, default=None, help="출력 1M 토큰당 달러")
    ev = sub.add_parser("evaluate")
    ev.add_argument("--out", default=None, help="결과 파일(기본 data/eval/retrieval_eval_v1_<오늘>.json)")
    ev.add_argument("--details-out", default=None, help="선택적 질의·방식별 상위 공고 상세 JSONL")
    gr = sub.add_parser("rrf-grid")
    gr.add_argument("--out", default=None, help="결과 파일(기본 data/eval/rrf_grid_<오늘>.json)")
    i = sub.add_parser("ineligible")
    i.add_argument("--profiles", type=int, default=100)
    sub.add_parser("nomatch")
    sub.add_parser("claude")
    ap_ = sub.add_parser("augment-pool")
    ap_.add_argument("--tag", required=True, help="어느 데이터에서 찾은 쌍인지(예: builtin·kordoc)")
    aj = sub.add_parser("augment-judge")
    aj.add_argument("--workers", type=int, default=6)
    aj.add_argument("--model", default=JUDGE_MODEL)
    sub.add_parser("augment-qrels")
    sh = sub.add_parser("augment-sheet")
    sh.add_argument("--force", action="store_true", help="이미 있는 human_labels.csv를 새로 만든다(채운 값이 지워진다)")
    a = ap.parse_args(argv)
    return {"pool": cmd_pool, "judge": cmd_judge, "sheet": cmd_sheet, "qrels": cmd_qrels, "evaluate": cmd_evaluate, "rrf-grid": cmd_rrf_grid,
            "ineligible": cmd_ineligible, "nomatch": cmd_nomatch, "claude": cmd_claude, "augment-pool": cmd_augment_pool,
            "augment-judge": cmd_augment_judge, "augment-qrels": cmd_augment_qrels, "augment-sheet": cmd_augment_sheet}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
