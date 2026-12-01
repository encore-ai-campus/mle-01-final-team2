"""임베딩 모델 비교(ADR-1): 같은 검색 평가셋(qrels v1.1)에서 dense·hybrid(BM25+벡터 RRF)를 임베딩 모델만 바꿔 잰다.

후보(기초 설계서 부록 D ADR-1, 수업자료 검토 #10)
- openai-3-small: text-embedding-3-small 512차원(지금 쓰는 평가·로컬 모델). 기존 색인(data/index)의 벡터를 내용 해시가 같으면 다시 쓴다
- kure-v1: nlpai-lab/KURE-v1(로컬 sentence-transformers, CPU)
- bge-m3: BAAI/bge-m3(dense 출력만)
- e5-large: intfloat/multilingual-e5-large(질의 "query: ", 문서 "passage: " 접두어가 필요하다)
- e5-small: intfloat/multilingual-e5-small(참고용. 접두어 배선 확인과 크기에 따른 차이를 보려고 넣었다. 후보가 아니다)

로컬 모델은 HF 캐시(~/.cache/huggingface/hub)에 있을 때만 돈다. 없으면 내려받지 않고 '다운로드 승인 필요(크기)'로 적는다.

재는 것: recall@5·nDCG@10·MRR(retrieval_eval.metrics와 같은 규칙: 판정 없는 공고는 순위에서 뺀다), 차원, 색인 생성 시간,
CPU 질의 지연(한 건씩, 중앙값·p95), 토큰 길이·잘림 수(모델 입력 상한 기준), 라이선스. OpenAI는 토큰 수와 비용도 적는다.

단계(가상환경이 둘로 나뉜다: 엔진은 프로젝트 .venv, 로컬 모델은 torch가 있는 다른 venv에서도 돌 수 있게 이 단계는 numpy·sentence-transformers만 쓴다)
  python tools/embedding_compare.py export   [--data-root 본 체크아웃]   # 모집 중 공고 청크·질의 → 캐시 폴더
  python tools/embedding_compare.py embed --model kure-v1 [--threads 2]  # 문서·질의 임베딩, 시간·지연·토큰 → 캐시
  python tools/embedding_compare.py embed --model openai-3-small         # OPEN_API 키(.env)
  python tools/embedding_compare.py evaluate [--data-root ...]          # 캐시된 모델 전부를 같은 qrels로 평가
  python tools/embedding_compare.py tokens                              # 토크나이저만으로 말뭉치 전체 토큰 길이·잘림 수
  python tools/embedding_compare.py status                              # 모델별 캐시·HF 캐시 상태

캐시와 결과는 data/eval/ 아래(추적하지 않는다, 커밋하지 않는다). 기본 캐시: data/eval/embedding_compare/
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("EMBED_COMPARE_DIR") or ROOT / "data/eval/embedding_compare")
HF_HUB = Path(os.environ.get("HF_HUB_CACHE") or Path.home() / ".cache/huggingface/hub")
MAX_CHARS = 2000  # agent/rag/embedder.py와 같다(OpenAI 쪽 입력 자르기)
OPENAI_PRICE_PER_1M = 0.02  # text-embedding-3-small 단가(달러/1M 토큰, OpenAI 가격표 기준 — 바뀌면 고친다)

MODELS: dict[str, dict] = {
    "openai-3-small": {"kind": "openai", "model_id": "text-embedding-3-small", "dim": 512, "max_tokens": 8191,
                       "license": "상용 API(OpenAI 이용약관), 가중치 비공개", "query_prefix": "", "doc_prefix": ""},
    "kure-v1": {"kind": "st", "model_id": "nlpai-lab/KURE-v1", "max_tokens": 8192, "license": "MIT",
                "query_prefix": "", "doc_prefix": "", "download_gb": 2.3},
    "bge-m3": {"kind": "st", "model_id": "BAAI/bge-m3", "max_tokens": 8192, "license": "MIT",
               "query_prefix": "", "doc_prefix": "", "download_gb": 2.3},
    "e5-large": {"kind": "st", "model_id": "intfloat/multilingual-e5-large", "max_tokens": 512, "license": "MIT",
                 "query_prefix": "query: ", "doc_prefix": "passage: ", "download_gb": 2.2},
    "e5-small": {"kind": "st", "model_id": "intfloat/multilingual-e5-small", "max_tokens": 512, "license": "MIT",
                 "query_prefix": "query: ", "doc_prefix": "passage: ", "download_gb": 0.47, "reference_only": True},
}


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def text_sha(text: str) -> str:
    """agent/rag/dense.py의 sha와 같은 값(기존 색인 벡터를 다시 쓰려고 맞춘다)."""
    return hashlib.sha256(text[:MAX_CHARS].encode("utf-8")).hexdigest()[:16]


def with_prefix(texts, prefix: str) -> list[str]:
    """e5 계열은 질의에 'query: ', 문서에 'passage: '를 붙여야 학습 때와 같은 분포가 된다. 접두어가 없으면 그대로."""
    return [prefix + t for t in texts] if prefix else list(texts)


# ---------- HF 캐시 ----------

def _repo_dir(model_id: str, hub: Path | None = None) -> Path:
    return (hub or HF_HUB) / ("models--" + model_id.replace("/", "--"))


def hf_snapshot(model_id: str, hub: Path | None = None) -> Path | None:
    """캐시에서 바로 읽을 수 있는 스냅샷 폴더(modules.json과 가중치가 같이 있는 것). refs/main이 가리키는 것을 먼저 본다."""
    repo = _repo_dir(model_id, hub)
    snaps = repo / "snapshots"
    if not snaps.is_dir():
        return None
    order = []
    ref = repo / "refs" / "main"
    if ref.exists():
        order.append(snaps / ref.read_text().strip())
    order += sorted(p for p in snaps.iterdir() if p.is_dir() and p not in order)
    for s in order:
        if (s / "modules.json").exists() and any((s / w).exists() for w in ("model.safetensors", "pytorch_model.bin")):
            return s
    return None


def hf_size_gb(model_id: str, hub: Path | None = None) -> float | None:
    repo = _repo_dir(model_id, hub)
    if not repo.is_dir():
        return None
    seen = {f.resolve() for f in repo.rglob("*") if f.is_file()}  # 스냅샷이 blobs를 가리키는 링크면 한 번만 센다
    total = sum(f.stat().st_size for f in seen)
    return round(total / 1e9, 2)


def availability(key: str, hub: Path | None = None) -> dict:
    spec = MODELS[key]
    if spec["kind"] == "openai":
        return {"available": True, "note": "API"}
    snap = hf_snapshot(spec["model_id"], hub)
    if snap is None:
        return {"available": False, "note": f"다운로드 승인 필요(약 {spec.get('download_gb', '?')}GB)"}
    return {"available": True, "snapshot": str(snap), "cache_gb": hf_size_gb(spec["model_id"], hub)}


# ---------- 임베더 ----------

class STEmbedder:
    """로컬 sentence-transformers(CPU). 내려받지 않는다(캐시 폴더 경로로 직접 연다)."""

    def __init__(self, key: str, threads: int | None = None, hub: Path | None = None):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        import torch
        from sentence_transformers import SentenceTransformer

        if threads:
            torch.set_num_threads(threads)
        self.key, self.spec = key, MODELS[key]
        snap = hf_snapshot(self.spec["model_id"], hub)
        if snap is None:
            raise FileNotFoundError(availability(key, hub)["note"])
        self.model = SentenceTransformer(str(snap), device="cpu")
        self.model.max_seq_length = min(self.model.max_seq_length or self.spec["max_tokens"], self.spec["max_tokens"])
        self.dim = int(self.model.get_sentence_embedding_dimension())
        self.usage_tokens = 0

    def encode(self, texts, kind: str, batch: int = 32) -> np.ndarray:
        pre = self.spec["query_prefix"] if kind == "query" else self.spec["doc_prefix"]
        return np.asarray(self.model.encode(with_prefix(texts, pre), batch_size=batch, normalize_embeddings=True,
                                            convert_to_numpy=True, show_progress_bar=False), dtype=np.float32)

    def token_lengths(self, texts, kind: str) -> list[int]:
        pre = self.spec["query_prefix"] if kind == "query" else self.spec["doc_prefix"]
        tok = self.model.tokenizer
        return [len(ids) for ids in tok(with_prefix(texts, pre), add_special_tokens=True, truncation=False)["input_ids"]]


class OpenAIEmbedder:
    """OpenAI /v1/embeddings. 응답의 usage로 토큰 수를 센다(비용 계산)."""

    def __init__(self, key: str, api_key: str):
        from openai import OpenAI

        self.key, self.spec = key, MODELS[key]
        self.dim = self.spec["dim"]
        self._client = OpenAI(api_key=api_key, timeout=60, max_retries=2)
        self.usage_tokens = 0

    def __repr__(self) -> str:
        return f"OpenAIEmbedder(model={self.spec['model_id']!r}, dim={self.dim})"

    def encode(self, texts, kind: str, batch: int = 256) -> np.ndarray:
        out = []
        texts = list(texts)
        for k in range(0, len(texts), batch):
            r = self._client.embeddings.create(model=self.spec["model_id"], dimensions=self.dim,
                                               input=[t[:MAX_CHARS] or " " for t in texts[k:k + batch]])
            self.usage_tokens += int(getattr(r.usage, "prompt_tokens", 0) or 0)
            out += [d.embedding for d in sorted(r.data, key=lambda d: d.index)]
        m = np.asarray(out, dtype=np.float32)
        return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)

    def token_lengths(self, texts, kind: str) -> list[int] | None:
        return None  # tiktoken이 없어 청크별 길이는 못 센다. 합계는 usage_tokens


def make_embedder(key: str, threads: int | None = None, env_file: Path | None = None):
    spec = MODELS[key]
    if spec["kind"] == "openai":
        sys.path.insert(0, str(ROOT / "tools"))
        from silver_labels import load_key
        api_key = load_key(env_file) if env_file else load_key()
        if not api_key:
            raise RuntimeError("OPEN_API 키가 없다")
        return OpenAIEmbedder(key, api_key)
    return STEmbedder(key, threads)


# ---------- 측정 ----------

def query_latency(emb, queries: list[str], warmup: int = 3) -> dict:
    """질의 한 건씩 임베딩하는 시간(ms). 앞 몇 건은 데우기로 버린다."""
    for q in queries[:warmup]:
        emb.encode([q], "query")
    ts = []
    for q in queries:
        t0 = time.perf_counter()
        emb.encode([q], "query")
        ts.append((time.perf_counter() - t0) * 1000)
    ts.sort()
    return {"n": len(ts), "median_ms": round(statistics.median(ts), 1), "p95_ms": round(ts[min(len(ts) - 1, int(0.95 * len(ts)))], 1)}


def token_stats(lengths: list[int] | None, max_tokens: int) -> dict | None:
    if not lengths:
        return None
    s = sorted(lengths)
    return {"mean": round(sum(s) / len(s), 1), "p95": s[int(0.95 * (len(s) - 1))], "max": s[-1],
            "truncated": sum(x > max_tokens for x in s), "truncated_share": round(sum(x > max_tokens for x in s) / len(s), 4),
            "max_tokens": max_tokens}


def reuse_openai_vectors(index_dir: Path, ids: list[str], shas: list[str]) -> dict[int, np.ndarray]:
    """기존 OpenAI 색인(agent/rag/dense.py 형식)에서 청크 id·내용 해시가 같은 벡터를 가져온다."""
    if not (index_dir / "vectors.npy").exists():
        return {}
    o_ids = json.loads((index_dir / "ids.json").read_text(encoding="utf-8"))
    o_sha = json.loads((index_dir / "sha.json").read_text(encoding="utf-8"))
    o_vec = np.load(index_dir / "vectors.npy")
    old = {f"{c}|{h}": i for i, (c, h) in enumerate(zip(o_ids, o_sha))}
    return {i: o_vec[old[f"{c}|{h}"]].astype(np.float32) for i, (c, h) in enumerate(zip(ids, shas)) if f"{c}|{h}" in old}


def embed_model(key: str, emb, corpus: list[dict], queries: list[dict], out: Path, reuse_dir: Path | None = None,
                batch: int = 32, latency_threads: list[int] | None = None) -> dict:
    """문서·질의를 임베딩해 out/<key>/에 둔다. meta에 시간·지연·토큰을 적는다."""
    d = out / key
    d.mkdir(parents=True, exist_ok=True)
    texts = [c["text"] for c in corpus]
    ids = [c["chunk_id"] for c in corpus]
    shas = [text_sha(t) for t in texts]
    reused = reuse_openai_vectors(reuse_dir, ids, shas) if reuse_dir else {}
    todo = [i for i in range(len(texts)) if i not in reused]
    vecs = np.zeros((len(texts), emb.dim), dtype=np.float32)
    for i, v in reused.items():
        vecs[i] = v / (np.linalg.norm(v) or 1.0)
    t0 = time.perf_counter()
    tok0 = emb.usage_tokens
    if todo:
        part = emb.encode([texts[i] for i in todo], "doc", batch=batch)
        vecs[todo] = part
    build_s = time.perf_counter() - t0
    doc_tokens_api = emb.usage_tokens - tok0
    qtexts = [q["query"] for q in queries]
    qvecs = emb.encode(qtexts, "query")
    lat = {"default": query_latency(emb, qtexts)}
    if latency_threads and MODELS[key]["kind"] == "st":
        import torch
        keep = torch.get_num_threads()
        for n in latency_threads:
            torch.set_num_threads(n)
            lat[f"threads_{n}"] = query_latency(emb, qtexts)
        torch.set_num_threads(keep)
    np.save(d / "vectors.npy", vecs.astype(np.float16))
    np.save(d / "qvecs.npy", qvecs.astype(np.float32))
    (d / "ids.json").write_text(json.dumps(ids), encoding="utf-8")
    (d / "qids.json").write_text(json.dumps([q["qid"] for q in queries]), encoding="utf-8")
    per_doc = (build_s / len(todo)) if todo else None
    meta = {"model": key, **{k: MODELS[key][k] for k in ("model_id", "license", "max_tokens", "query_prefix", "doc_prefix")},
            "dim": int(emb.dim), "chunks": len(texts), "embedded_now": len(todo), "reused": len(reused),
            "build_seconds": round(build_s, 1), "build_seconds_full_estimate": round(per_doc * len(texts), 1) if per_doc else None,
            "docs_per_second": round(len(todo) / build_s, 2) if todo and build_s else None,
            "query_latency": lat, "doc_tokens": token_stats(emb.token_lengths(texts, "doc"), MODELS[key]["max_tokens"]),
            "query_tokens": token_stats(emb.token_lengths(qtexts, "query"), MODELS[key]["max_tokens"]),
            "cpu_threads": _threads(), "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if MODELS[key]["kind"] == "openai":
        api_tokens = emb.usage_tokens
        meta["api"] = {"tokens_total": api_tokens, "tokens_docs": doc_tokens_api, "tokens_queries": api_tokens - doc_tokens_api,
                       "cost_usd": round(api_tokens / 1e6 * OPENAI_PRICE_PER_1M, 5), "price_per_1m_usd": OPENAI_PRICE_PER_1M,
                       "chars_truncated": sum(len(t) > MAX_CHARS for t in texts),
                       "note": "질의 지연은 네트워크 왕복을 포함한다(로컬 CPU 계산이 아니다)"}
    _write_json(d / "meta.json", meta)
    return meta


def _threads() -> int | None:
    try:
        import torch
        return torch.get_num_threads()
    except ImportError:
        return None


# ---------- 평가 ----------

def mrr(ranked: list[str], qrel: dict[str, int | None]) -> float | None:
    """판정 없는 공고를 뺀 순위에서 첫 관련(rel>=1) 공고의 역순위. 관련 공고가 하나도 없으면 None."""
    if not any(r is not None and r >= 1 for r in qrel.values()):
        return None
    cond = [n for n in ranked if qrel.get(n) is not None]
    for i, n in enumerate(cond, 1):
        if qrel[n] >= 1:
            return 1.0 / i
    return 0.0


class QueryVecs:
    """미리 계산한 질의 벡터를 HybridRetriever의 embedder 자리에 넣는다(.embed([q]) 모양)."""

    def __init__(self, qtexts: list[str], qvecs: np.ndarray):
        self.map = {q: v for q, v in zip(qtexts, qvecs)}

    def embed(self, texts):
        return [self.map[t].tolist() for t in texts]


def evaluate_models(engine, keys: list[str], cache: Path, qrels: dict[str, dict], queries: list[dict]) -> dict:
    from agent.rag.dense import DenseIndex
    from agent.rag.hybrid import HybridRetriever
    from retrieval_eval import _mean, metrics, notice_rank

    open_ids = {n["notice_id"] for n in engine.notices if engine.is_open(n)}
    by_chunk = {c["chunk_id"]: c for c in engine.chunks}
    qtexts = [q["query"] for q in queries]

    def score(rank_fn) -> dict:
        per = []
        for q in queries:
            if q["kind"] != "normal":
                continue
            ids = [n for n, _ in notice_rank(rank_fn(q["query"]), 50)]
            m = metrics(ids, qrels.get(q["qid"], {}))
            m["mrr"] = mrr(ids, qrels.get(q["qid"], {}))
            m["qid"] = q["qid"]
            per.append(m)
        return {"normal_queries": len(per), **{k: _mean([m[k] for m in per]) for k in ("recall@5", "ndcg@10", "mrr", "recall@5_strict", "unjudged@10")},
                "per_query_ndcg@10": {m["qid"]: m["ndcg@10"] for m in per}}

    res = {"bm25": {"method": "bm25", **score(lambda q: engine.bm25.search(q, open_ids, top=200))}}
    for key in keys:
        d = cache / key
        ids = json.loads((d / "ids.json").read_text(encoding="utf-8"))
        qids = json.loads((d / "qids.json").read_text(encoding="utf-8"))
        qv = np.load(d / "qvecs.npy")
        order = {qid: i for i, qid in enumerate(qids)}
        dense = DenseIndex(ids, np.load(d / "vectors.npy"), json.loads((d / "meta.json").read_text(encoding="utf-8")))
        qmap = QueryVecs(qtexts, np.vstack([qv[order[q["qid"]]] for q in queries]))
        hy = HybridRetriever(engine.chunks, engine.bm25, dense, qmap)
        missing = sum(1 for c in engine.chunks if c["notice_id"] in open_ids and c["chunk_id"] not in dense.pos)

        def dense_fn(q, _dense=dense, _qmap=qmap):
            hits = _dense.search(_qmap.embed([q])[0], lambda cid: (c := by_chunk.get(cid)) is not None and c["notice_id"] in open_ids, top=200)
            return [(s, by_chunk[cid]) for cid, s in hits]

        res[key] = {"dense": score(dense_fn), "hybrid_rrf": score(lambda q, _hy=hy: _hy.search(q, open_ids, top=200)),
                    "open_chunks_missing_from_index": missing}
        print(key, json.dumps({m: {k: v for k, v in res[key][m].items() if not k.startswith("per_query")} for m in ("dense", "hybrid_rrf")},
                              ensure_ascii=False), flush=True)
    base = res.get("openai-3-small")
    if base:
        for key in keys:
            for m in ("dense", "hybrid_rrf"):
                res[key][m]["ndcg@10_diff_vs_openai"] = paired_diff(res[key][m]["per_query_ndcg@10"], base[m]["per_query_ndcg@10"])
    return res


def paired_diff(a: dict[str, float | None], b: dict[str, float | None], n_boot: int = 2000, seed: int = 0) -> dict | None:
    """질의별 짝 차이(a-b)의 평균과 부트스트랩 95% 구간, 이긴·진 질의 수. 질의 40개라 구간이 넓다."""
    d = [a[q] - b[q] for q in a if a.get(q) is not None and b.get(q) is not None]
    if not d:
        return None
    rng = np.random.default_rng(seed)
    arr = np.asarray(d)
    boots = arr[rng.integers(0, len(arr), (n_boot, len(arr)))].mean(axis=1)
    return {"n": len(d), "mean": round(float(arr.mean()), 4), "ci95": [round(float(np.percentile(boots, 2.5)), 4), round(float(np.percentile(boots, 97.5)), 4)],
            "wins": int((arr > 1e-9).sum()), "losses": int((arr < -1e-9).sum()), "ties": int((np.abs(arr) <= 1e-9).sum())}


HEAD_SECTIONS = ("title_summary", "title_body")


def head_chunks(corpus: list[dict]) -> list[dict]:
    """공고마다 머리 청크 하나(제목+요약 청크, 없으면 제목+본문, 그것도 없으면 첫 청크). CPU에서 큰 모델을 돌릴 수 있게 줄인 말뭉치.

    운영 색인(모든 청크)과 다르다. 모델끼리 같은 말뭉치에서 비교하려는 용도이고, 전체 말뭉치와의 차이는 OpenAI로 따로 잰다.
    """
    by_notice: dict[str, list[dict]] = {}
    for c in corpus:
        by_notice.setdefault(c["notice_id"], []).append(c)

    def rank(c: dict) -> tuple[int, str]:
        sec = c["chunk_id"].split("#", 1)[-1].split(":", 1)[0]
        return (HEAD_SECTIONS.index(sec) if sec in HEAD_SECTIONS else len(HEAD_SECTIONS), c["chunk_id"].rsplit(":", 1)[-1].zfill(4))

    return [min(cs, key=rank) for cs in by_notice.values()]


# ---------- 명령 ----------

def _use_data_root(root: Path) -> None:
    """엔진·데이터를 다른 체크아웃(본 체크아웃의 추적하지 않는 data/)에서 읽는다. 코드가 같은 커밋일 때만 쓴다."""
    for p in (str(root), str(root / "tools")):
        sys.path.insert(0, p)


def cmd_export(a) -> int:
    root = Path(a.data_root).resolve() if a.data_root else ROOT
    _use_data_root(root)
    from graphrag.engine import Engine
    e = Engine()
    open_ids = {n["notice_id"] for n in e.notices if e.is_open(n)}
    corpus = [{"chunk_id": c["chunk_id"], "notice_id": c["notice_id"], "text": c["text"]} for c in e.chunks if c["notice_id"] in open_ids]
    if a.subset == "head":
        corpus = head_chunks(corpus)
    queries = _jsonl(root / "data/eval/retrieval/v1/queries.jsonl")
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / "corpus.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in corpus), encoding="utf-8", newline="\n")
    (CACHE / "queries.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in queries), encoding="utf-8", newline="\n")
    _write_json(CACHE / "corpus_meta.json", {"data_root": str(root), "cleaned": (root / "data/cleaned/LATEST").read_text().strip(),
                                             "subset": a.subset, "open_notices": len(open_ids), "chunks_all": len(e.chunks), "chunks_open": len(corpus),
                                             "queries": len(queries), "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    print(f"모집 중 공고 {len(open_ids)}, 청크 {len(corpus)}(전체 {len(e.chunks)}), 질의 {len(queries)} → {CACHE}")
    return 0


def cmd_embed(a) -> int:
    av = availability(a.model)
    if not av["available"]:
        print(f"{a.model}: {av['note']} — 내려받지 않는다", file=sys.stderr)
        return 2
    corpus, queries = _jsonl(CACHE / "corpus.jsonl"), _jsonl(CACHE / "queries.jsonl")
    if a.limit:
        corpus = corpus[: a.limit]
    emb = make_embedder(a.model, a.threads, Path(a.env_file) if a.env_file else None)
    reuse = Path(a.reuse_index) if a.reuse_index and MODELS[a.model]["kind"] == "openai" else None
    meta = embed_model(a.model, emb, corpus, queries, CACHE, reuse, batch=a.batch,
                       latency_threads=[int(x) for x in a.latency_threads.split(",")] if a.latency_threads else None)
    print(json.dumps(meta, ensure_ascii=False))
    return 0


def cmd_evaluate(a) -> int:
    root = Path(a.data_root).resolve() if a.data_root else ROOT
    sys.path.insert(0, str(ROOT / "tools"))
    _use_data_root(root)
    from graphrag.engine import Engine
    qd = Path(a.qrels_dir) if a.qrels_dir else root / "data/eval/retrieval/v1_1"
    qrels: dict[str, dict] = {}
    for r in _jsonl(qd / "qrels.jsonl"):
        qrels.setdefault(r["qid"], {})[r["notice_id"]] = r["rel"]
    queries = _jsonl(CACHE / "queries.jsonl")
    keys = [k for k in MODELS if (CACHE / k / "meta.json").exists() and (not a.models or k in a.models.split(","))]
    res = evaluate_models(Engine(), keys, CACHE, qrels, queries)
    models = {}
    for k in MODELS:
        meta = json.loads((CACHE / k / "meta.json").read_text(encoding="utf-8")) if k in keys else None
        models[k] = {"availability": availability(k), "license": MODELS[k]["license"], "model_id": MODELS[k]["model_id"],
                     "reference_only": MODELS[k].get("reference_only", False), "meta": meta, "retrieval": res.get(k)}
    out = {"measured_at": date.today().isoformat(), "qrels": str(qd / "qrels.jsonl"), "corpus": json.loads((CACHE / "corpus_meta.json").read_text(encoding="utf-8")),
           "note": "qrels 후보 풀은 bm25·OpenAI dense 상위 20(+rrf 상위 10)으로 만들었다. 다른 모델이 찾은 판정 없는 공고는 0이 아니라 순위에서 뺐다(unjudged@10 같이 적음). OpenAI에 유리한 편향이 있을 수 있다",
           "bm25": res["bm25"], "models": models}
    p = Path(a.out) if a.out else ROOT / f"data/eval/embedding_compare_{date.today():%Y%m%d}.json"
    _write_json(p, out)
    print(f"→ {p}")
    return 0


def cmd_tokens(a) -> int:
    """토크나이저만 불러 말뭉치 전체의 토큰 길이·잘림 수를 센다(임베딩은 하지 않는다). 캐시에 있는 모델만."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from transformers import AutoTokenizer
    texts = [c["text"] for c in _jsonl(CACHE / "corpus.jsonl")]
    out = {}
    for k, spec in MODELS.items():
        snap = hf_snapshot(spec["model_id"]) if spec["kind"] == "st" else None
        if snap is None:
            out[k] = {"note": availability(k)["note"]}
            continue
        tok = AutoTokenizer.from_pretrained(str(snap))
        lens = [len(x) for x in tok(with_prefix(texts, spec["doc_prefix"]), add_special_tokens=True, truncation=False)["input_ids"]]
        out[k] = token_stats(lens, spec["max_tokens"])
        print(k, json.dumps(out[k], ensure_ascii=False), flush=True)
    _write_json(CACHE / "token_stats.json", {"chunks": len(texts), "models": out})
    return 0


def cmd_status(a) -> int:
    for k in MODELS:
        print(k, json.dumps({**availability(k), "cached_vectors": (CACHE / k / "meta.json").exists()}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export")
    ex.add_argument("--data-root", default=None, help="data/가 있는 체크아웃(기본: 이 저장소)")
    ex.add_argument("--subset", choices=("all", "head"), default="all", help="head: 공고마다 머리 청크 하나(CPU 비교용)")
    em = sub.add_parser("embed")
    em.add_argument("--model", required=True, choices=list(MODELS))
    em.add_argument("--threads", type=int, default=None, help="torch CPU 스레드(기본: torch 기본값)")
    em.add_argument("--latency-threads", default="2", help="추가로 질의 지연을 잴 스레드 수(쉼표). 빈 값이면 생략")
    em.add_argument("--batch", type=int, default=32)
    em.add_argument("--limit", type=int, default=0, help="앞 N개 청크만(시험용)")
    em.add_argument("--reuse-index", default=None, help="OpenAI: 다시 쓸 기존 색인 폴더(data/index/dense_text-embedding-3-small_512)")
    em.add_argument("--env-file", default=None, help="OpenAI: OPEN_API 키를 읽을 .env(기본: 이 저장소 .env)")
    ev = sub.add_parser("evaluate")
    ev.add_argument("--data-root", default=None)
    ev.add_argument("--qrels-dir", default=None, help="기본 <data-root>/data/eval/retrieval/v1_1")
    ev.add_argument("--models", default=None, help="쉼표로 고른 모델만")
    ev.add_argument("--out", default=None)
    sub.add_parser("status")
    sub.add_parser("tokens")
    a = ap.parse_args(argv)
    return {"export": cmd_export, "embed": cmd_embed, "evaluate": cmd_evaluate, "status": cmd_status, "tokens": cmd_tokens}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
