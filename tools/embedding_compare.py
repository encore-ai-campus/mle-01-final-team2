"""임베딩 모델 비교(ADR-1): 같은 검색 평가셋(qrels v1.1)에서 dense·hybrid(BM25+벡터 RRF)를 임베딩 모델만 바꿔 잰다.

후보(기초 설계서 부록 D ADR-1, 수업자료 검토 #10)
- openai-3-small: text-embedding-3-small 512차원(지금 쓰는 평가·로컬 모델). 기존 색인(data/index)의 벡터를 내용 해시가 같으면 다시 쓴다
- kure-v1: nlpai-lab/KURE-v1(로컬 sentence-transformers, CPU)
- bge-m3: BAAI/bge-m3(dense 출력만)
- e5-large: intfloat/multilingual-e5-large(질의 "query: ", 문서 "passage: " 접두어가 필요하다)
- e5-small: intfloat/multilingual-e5-small(참고용. 접두어 배선 확인과 크기에 따른 차이를 보려고 넣었다. 후보가 아니다)
- embeddinggemma-2: google/embeddinggemma-2(Apache-2.0, 768차원, 8,192토큰). 텍스트 탑만 올린다(270M). 질의 "task: search result | query: ",
  문서 "title: none | text: " 접두어. fp16을 쓰면 NaN이 나므로 bf16(GPU) 또는 fp32(CPU)로 돌린다(모델 카드). 사용자 결정(2026-12-06, 팀 검토 전)

로컬 모델은 HF 캐시(~/.cache/huggingface/hub)에 있을 때만 돈다. 없으면 내려받지 않고 '다운로드 승인 필요(크기)'로 적는다.
--allow-download를 주면 내려받는다(GPU 서버용). --device cuda면 GPU에서 돈다(KURE·bge는 fp16, Gemma는 bf16).

재는 것: recall@5·nDCG@10·MRR(retrieval_eval.metrics와 같은 규칙: 판정 없는 공고는 순위에서 뺀다), 차원, 색인 생성 시간,
CPU 질의 지연(한 건씩, 중앙값·p95), 토큰 길이·잘림 수(모델 입력 상한 기준), 라이선스. OpenAI는 토큰 수와 비용도 적는다.

단계(가상환경이 둘로 나뉜다: 엔진은 프로젝트 .venv, 로컬 모델은 torch가 있는 다른 venv에서도 돌 수 있게 이 단계는 numpy·sentence-transformers만 쓴다)
  python tools/embedding_compare.py export   [--data-root 본 체크아웃]   # 모집 중 공고 청크·질의 → 캐시 폴더
  python tools/embedding_compare.py embed --model kure-v1 [--threads 2]  # 문서·질의 임베딩, 시간·지연·토큰 → 캐시
  python tools/embedding_compare.py embed --model openai-3-small         # OPEN_API 키(.env)
  python tools/embedding_compare.py evaluate [--data-root ...]          # 캐시된 모델 전부를 같은 qrels로 평가
  python tools/embedding_compare.py tokens                              # 토크나이저만으로 말뭉치 전체 토큰 길이·잘림 수
  python tools/embedding_compare.py status                              # 모델별 캐시·HF 캐시 상태
  python tools/embedding_compare.py augment pool|judge|qrels            # 판정 보강: 각 모델 상위의 판정 없는 쌍 → A/B 판정(외부 API) → v1_2_embed
  python tools/embedding_compare.py evaluate --qrels-dir data/eval/retrieval/v1_2_embed
  python tools/embedding_compare.py log-mlflow <결과 JSON>              # 모델 × dense·hybrid run(기본 sqlite:///data/mlflow/mlflow.db)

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
    "embeddinggemma-2": {"kind": "st", "model_id": "google/embeddinggemma-2", "max_tokens": 8192, "license": "Apache-2.0",
                         "query_prefix": "task: search result | query: ", "doc_prefix": "title: none | text: ",
                         "download_gb": 1.5, "gpu_dtype": "bfloat16", "no_fp16": True,
                         "config_kwargs": {"vision_config": None, "audio_config": None}},
    # 파인튜닝판(tools/embedding_finetune.py train 결과 폴더). 접두어·bf16은 원본과 같다. 저장본은 이미 텍스트 전용이다
    "embeddinggemma-2-ft": {"kind": "st", "model_id": os.environ.get("EMBED_FT_MODEL", "data/eval/embedding_finetune/models/embeddinggemma-2-ft/final"),
                            "max_tokens": 8192, "license": "Apache-2.0(파인튜닝판)", "query_prefix": "task: search result | query: ",
                            "doc_prefix": "title: none | text: ", "gpu_dtype": "bfloat16", "no_fp16": True, "local": True},
    # 2차 파인튜닝판: 문장형(자연어) 합성 질의만으로 학습(embedding_finetune.py --tag natural)
    "embeddinggemma-2-ft-nat": {"kind": "st", "model_id": os.environ.get("EMBED_FT_NAT_MODEL", "data/eval/embedding_finetune/models/embeddinggemma-2-ft-nat/final"),
                                "max_tokens": 8192, "license": "Apache-2.0(파인튜닝판)", "query_prefix": "task: search result | query: ",
                                "doc_prefix": "title: none | text: ", "gpu_dtype": "bfloat16", "no_fp16": True, "local": True},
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


def model_dir(spec: dict, hub: Path | None = None) -> Path | None:
    """로컬 폴더 모델(local)은 그 폴더, 아니면 HF 캐시 스냅숏."""
    if spec.get("local"):
        d = Path(spec["model_id"])
        return d if (d / "modules.json").exists() else None
    return hf_snapshot(spec["model_id"], hub)


def availability(key: str, hub: Path | None = None) -> dict:
    spec = MODELS[key]
    if spec["kind"] == "openai":
        return {"available": True, "note": "API"}
    if spec.get("local"):
        d = model_dir(spec)
        return {"available": d is not None, "note": "로컬 폴더" if d else f"폴더 없음: {spec['model_id']}(EMBED_FT_MODEL)"}
    snap = hf_snapshot(spec["model_id"], hub)
    if snap is None:
        return {"available": False, "note": f"다운로드 승인 필요(약 {spec.get('download_gb', '?')}GB)"}
    return {"available": True, "snapshot": str(snap), "cache_gb": hf_size_gb(spec["model_id"], hub)}


# ---------- 임베더 ----------

class STEmbedder:
    """로컬 sentence-transformers. 기본은 CPU·캐시 전용(내려받지 않는다). GPU 서버에서는 device="cuda", allow_download=True."""

    def __init__(self, key: str, threads: int | None = None, hub: Path | None = None, device: str = "cpu",
                 allow_download: bool = False):
        if not allow_download:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        import torch
        from sentence_transformers import SentenceTransformer

        if threads:
            torch.set_num_threads(threads)
        self.key, self.spec, self.device = key, MODELS[key], device
        snap = model_dir(self.spec, hub)
        if snap is None and not allow_download:
            raise FileNotFoundError(availability(key, hub)["note"])
        kw: dict = {}
        if self.spec.get("config_kwargs"):
            kw["config_kwargs"] = self.spec["config_kwargs"]
        if device != "cpu":  # GPU: 반정밀도. fp16에서 깨지는 모델(no_fp16)은 bf16
            kw["model_kwargs"] = {"torch_dtype": getattr(torch, self.spec.get("gpu_dtype", "float16"))}
        self.model = SentenceTransformer(str(snap) if snap else self.spec["model_id"], device=device, **kw)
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


def make_embedder(key: str, threads: int | None = None, env_file: Path | None = None, device: str = "cpu",
                  allow_download: bool = False):
    spec = MODELS[key]
    if spec["kind"] == "openai":
        sys.path.insert(0, str(ROOT / "tools"))
        from silver_labels import load_key
        api_key = load_key(env_file) if env_file else load_key()
        if not api_key:
            raise RuntimeError("OPEN_API 키가 없다")
        return OpenAIEmbedder(key, api_key)
    return STEmbedder(key, threads, device=device, allow_download=allow_download)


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
    if latency_threads and MODELS[key]["kind"] == "st" and getattr(emb, "device", "cpu") == "cpu":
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
            "dim": int(emb.dim), "device": getattr(emb, "device", "api"), "chunks": len(texts), "embedded_now": len(todo), "reused": len(reused),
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


def model_retrievers(engine, key: str, cache: Path, queries: list[dict]):
    """캐시된 벡터로 (dense 검색 함수, hybrid 검색 함수, 색인에 없는 모집 중 청크 수)를 만든다. 질의 벡터는 미리 잰 것을 쓴다."""
    from agent.rag.dense import DenseIndex
    from agent.rag.hybrid import HybridRetriever

    open_ids = {n["notice_id"] for n in engine.notices if engine.is_open(n)}
    by_chunk = {c["chunk_id"]: c for c in engine.chunks}
    d = cache / key
    ids = json.loads((d / "ids.json").read_text(encoding="utf-8"))
    qids = json.loads((d / "qids.json").read_text(encoding="utf-8"))
    qv = np.load(d / "qvecs.npy")
    order = {qid: i for i, qid in enumerate(qids)}
    dense = DenseIndex(ids, np.load(d / "vectors.npy"), json.loads((d / "meta.json").read_text(encoding="utf-8")))
    qmap = QueryVecs([q["query"] for q in queries], np.vstack([qv[order[q["qid"]]] for q in queries]))
    hy = HybridRetriever(engine.chunks, engine.bm25, dense, qmap)
    missing = sum(1 for c in engine.chunks if c["notice_id"] in open_ids and c["chunk_id"] not in dense.pos)

    def dense_fn(q):
        hits = dense.search(qmap.embed([q])[0], lambda cid: (c := by_chunk.get(cid)) is not None and c["notice_id"] in open_ids, top=200)
        return [(s, by_chunk[cid]) for cid, s in hits]

    def hybrid_fn(q):
        return hy.search(q, open_ids, top=200)

    hybrid_fn.retriever, hybrid_fn.allowed = hy, open_ids  # rrf-cv가 BM25·dense 순위를 꺼내 쓴다
    return dense_fn, hybrid_fn, missing


def evaluate_models(engine, keys: list[str], cache: Path, qrels: dict[str, dict], queries: list[dict]) -> dict:
    from retrieval_eval import _mean, metrics, notice_rank

    open_ids = {n["notice_id"] for n in engine.notices if engine.is_open(n)}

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
        dense_fn, hybrid_fn, missing = model_retrievers(engine, key, cache, queries)
        res[key] = {"dense": score(dense_fn), "hybrid_rrf": score(hybrid_fn), "open_chunks_missing_from_index": missing}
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
    if not av["available"] and not a.allow_download:
        print(f"{a.model}: {av['note']} — 내려받지 않는다", file=sys.stderr)
        return 2
    corpus, queries = _jsonl(CACHE / "corpus.jsonl"), _jsonl(CACHE / "queries.jsonl")
    if a.limit:
        corpus = corpus[: a.limit]
    emb = make_embedder(a.model, a.threads, Path(a.env_file) if a.env_file else None, device=a.device,
                        allow_download=a.allow_download)
    reuse = Path(a.reuse_index) if a.reuse_index and MODELS[a.model]["kind"] == "openai" else None
    meta = embed_model(a.model, emb, corpus, queries, CACHE, reuse, batch=a.batch,
                       latency_threads=[int(x) for x in a.latency_threads.split(",")] if a.latency_threads else None)
    print(json.dumps(meta, ensure_ascii=False))
    return 0


# --- RRF 가중치 재조정(교차검증) ---
RRF_KS = (10, 30, 60)
RRF_RATIOS = (0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 8.0, None)  # w_dense / w_bm25, None = dense만(w_bm25=0)


def rrf_configs(ks=RRF_KS, ratios=RRF_RATIOS) -> list[dict]:
    """격자의 (k, w_bm25, w_dense). dense만은 k와 상관없이 순위가 같아 한 번만 넣는다."""
    out = []
    for r in ratios:
        if r is None:
            out.append({"name": "dense_only", "k": 60, "w_bm25": 0.0, "w_dense": 1.0})
            continue
        for k in ks:
            out.append({"name": f"k{k}_d{r:g}", "k": k, "w_bm25": 1.0, "w_dense": float(r)})
    return out


def rrf_rerank(rows: list[dict], k: int, w_bm25: float, w_dense: float) -> list[tuple[float, dict]]:
    """agent/rag/hybrid.py _search_detailed와 같은 식·같은 안정 정렬. rows는 그 함수의 hits(rank_bm25·rank_dense·chunk).
    w_bm25=0이면 BM25에만 있는 청크는 점수 0으로 뒤로 간다."""
    # 운영 코드는 BM25 순위대로 넣고 dense에만 있는 청크를 dense 순위대로 뒤에 붙인 뒤 안정 정렬한다. 동점 처리를 같게 하려고 그 순서로 되돌린다
    rows = sorted(rows, key=lambda r: (0, r["rank_bm25"]) if r["rank_bm25"] is not None else (1, r["rank_dense"]))
    scored = []
    for r in rows:
        sb = w_bm25 / (k + r["rank_bm25"]) if r["rank_bm25"] is not None else 0.0
        sd = w_dense / (k + r["rank_dense"]) if r["rank_dense"] is not None else 0.0
        scored.append((sb + sd, r["chunk"]))
    return sorted(scored, key=lambda x: -x[0])


def cv_select(scores: dict[str, dict[str, float | None]], groups: dict[str, str], folds: int = 5, repeats: int = 20,
              seed: int = 0) -> dict:
    """scores[설정][qid] = nDCG@10. 질의를 묶음(groups, 예: 키워드형/문장형)별로 고르게 folds개로 나눠,
    학습 몫 평균이 가장 높은 설정을 시험 몫에 쓴다. repeats번 섞어 질의별 시험 점수를 평균낸다.
    같은 질의로 고르고 재는 과대평가를 피하려는 것이다."""
    rng = np.random.default_rng(seed)
    names = list(scores)
    qids = [q for q in groups if all(scores[n].get(q) is not None for n in names)]
    test: dict[str, list[float]] = {q: [] for q in qids}
    picks: dict[str, int] = {}
    for _ in range(repeats):
        fold_of: dict[str, int] = {}
        for g in sorted(set(groups[q] for q in qids)):
            members = [q for q in qids if groups[q] == g]
            for i, q in enumerate(rng.permutation(members)):
                fold_of[str(q)] = i % folds
        for f in range(folds):
            train = [q for q in qids if fold_of[q] != f]
            best = max(names, key=lambda n: (float(np.mean([scores[n][q] for q in train])), -names.index(n)))
            picks[best] = picks.get(best, 0) + 1
            for q in qids:
                if fold_of[q] == f:
                    test[q].append(scores[best][q])
    per_query = {q: float(np.mean(v)) for q, v in test.items()}
    return {"queries": len(qids), "folds": folds, "repeats": repeats, "cv_ndcg@10": round(float(np.mean(list(per_query.values()))), 4),
            "per_query_ndcg@10": per_query, "picks": dict(sorted(picks.items(), key=lambda x: -x[1]))}


def cmd_rrf_cv(a) -> int:
    """모델마다 BM25·dense 순위를 질의당 한 번 구하고, RRF 격자를 다시 매겨 nDCG@10을 잰 뒤 교차검증으로 설정을 고른다."""
    root = Path(a.data_root).resolve() if a.data_root else ROOT
    sys.path.insert(0, str(ROOT / "tools"))
    _use_data_root(root)
    from graphrag.engine import Engine
    from retrieval_eval import _mean, metrics, notice_rank
    qd = Path(a.qrels_dir)
    qrels: dict[str, dict] = {}
    for r in _jsonl(qd / "qrels.jsonl"):
        qrels.setdefault(r["qid"], {})[r["notice_id"]] = r["rel"]
    queries = [q for q in _jsonl(CACHE / "queries.jsonl") if q["kind"] == "normal"]
    groups = {q["qid"]: ("sentence" if q["qid"].startswith("S") else "keyword") for q in queries}
    keys = [k for k in MODELS if (CACHE / k / "meta.json").exists() and (not a.models or k in a.models.split(","))]
    cfgs = rrf_configs()
    engine = Engine()
    out = {"measured_at": date.today().isoformat(), "qrels": str(qd / "qrels.jsonl"), "configs": cfgs,
           "note": "격자는 agent/rag/hybrid.py와 같은 RRF 식(BM25·dense 각 상위 100). 교차검증은 키워드형·문장형을 고르게 나눈 5겹 x 20회. "
                   "baseline은 운영 설정(k=60, 1:1). 판정 없는 공고는 순위에서 뺐다", "models": {}}
    for key in keys:
        _, hybrid_fn, _ = model_retrievers(engine, key, CACHE, queries)
        hy, allowed = hybrid_fn.retriever, hybrid_fn.allowed
        rows = {q["qid"]: hy.search_detailed(q["query"], allowed, 200)["hits"] for q in queries}
        table, scores = [], {}
        for c in cfgs:
            per = {}
            for q in queries:
                ids = [n for n, _ in notice_rank(rrf_rerank(rows[q["qid"]], c["k"], c["w_bm25"], c["w_dense"]), 50)]
                per[q["qid"]] = metrics(ids, qrels.get(q["qid"], {}))
            scores[c["name"]] = {q: m["ndcg@10"] for q, m in per.items()}
            row = {"name": c["name"], **{x: _mean([m[x] for m in per.values()]) for x in ("ndcg@10", "recall@5", "unjudged@10")}}
            for g in ("keyword", "sentence"):
                row[f"ndcg@10_{g}"] = _mean([per[q]["ndcg@10"] for q in per if groups[q] == g])
            table.append(row)
        cv = cv_select(scores, groups, folds=a.folds, repeats=a.repeats)
        base = scores["k60_d1"]
        best_all = max(table, key=lambda r: r["ndcg@10"] or 0)
        out["models"][key] = {"grid": table, "baseline": next(r for r in table if r["name"] == "k60_d1"), "best_in_sample": best_all, "cv": cv,
                              "cv_diff_vs_baseline": paired_diff(cv["per_query_ndcg@10"], base),
                              "cv_diff_vs_baseline_sentence": paired_diff({q: v for q, v in cv["per_query_ndcg@10"].items() if groups[q] == "sentence"}, base),
                              "cv_diff_vs_baseline_keyword": paired_diff({q: v for q, v in cv["per_query_ndcg@10"].items() if groups[q] == "keyword"}, base),
                              "per_config_ndcg@10": scores}
        print(key, json.dumps({"baseline": out["models"][key]["baseline"]["ndcg@10"], "best_in_sample": [best_all["name"], best_all["ndcg@10"]],
                               "cv": cv["cv_ndcg@10"], "picks": list(cv["picks"].items())[:3],
                               "diff": out["models"][key]["cv_diff_vs_baseline"]}, ensure_ascii=False), flush=True)
    ref = out["models"].get("openai-3-small")
    if ref:
        for key, m in out["models"].items():
            m["cv_diff_vs_openai_baseline"] = paired_diff(m["cv"]["per_query_ndcg@10"], ref["per_config_ndcg@10"]["k60_d1"])
    p = Path(a.out) if a.out else ROOT / f"data/eval/rrf_cv_{date.today():%Y%m%d}.json"
    _write_json(p, out)
    print(f"→ {p}")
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


def embed_queries(key: str, emb, queries: list[dict], out: Path) -> dict:
    """문서 벡터는 그대로 두고 질의 벡터(qvecs.npy·qids.json)만 다시 만든다. 평가 질의를 늘릴 때 쓴다."""
    d = out / key
    if not (d / "vectors.npy").exists():
        raise FileNotFoundError(f"{d}: 문서 벡터가 없다. 먼저 embed를 돈다")
    qvecs = emb.encode([q["query"] for q in queries], "query")
    np.save(d / "qvecs.npy", qvecs.astype(np.float32))
    (d / "qids.json").write_text(json.dumps([q["qid"] for q in queries]), encoding="utf-8")
    return {"model": key, "queries": len(queries), "dim": int(qvecs.shape[1])}


def cmd_embed_queries(a) -> int:
    queries = _jsonl(CACHE / "queries.jsonl")
    emb = make_embedder(a.model, None, Path(a.env_file) if a.env_file else None, device=a.device, allow_download=a.allow_download)
    print(json.dumps(embed_queries(a.model, emb, queries, CACHE), ensure_ascii=False))
    return 0


def cmd_add_sentence_queries(a) -> int:
    """캐시 queries.jsonl에 문장형 평가 질의 v2(S01~S60)를 더한다(이미 있으면 건너뛴다)."""
    sys.path.insert(0, str(ROOT / "tools"))
    from retrieval_queries_sentence import as_rows
    p = CACHE / "queries.jsonl"
    rows = _jsonl(p)
    have = {r["qid"] for r in rows}
    add = [r for r in as_rows() if r["qid"] not in have]
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows + add), encoding="utf-8", newline="\n")
    print(f"질의 {len(rows)} + {len(add)} → {len(rows) + len(add)}")
    return 0


def unjudged_pairs(rankings: dict[str, dict[str, list[str]]], known: set[tuple[str, str]], k_dense: int, k_hybrid: int) -> list[dict]:
    """rankings[model][방식][qid] = 공고 순위. 각 모델 dense 상위 k_dense ∪ hybrid 상위 k_hybrid 중 판정 없는 (질의, 공고) 쌍.
    같은 쌍을 여러 모델이 찾으면 한 줄로 합치고 found_by에 모델을 모두 적는다."""
    rows: dict[tuple[str, str], dict] = {}
    for model, by_method in rankings.items():
        for method, k in (("dense", k_dense), ("hybrid_rrf", k_hybrid)):
            for qid, ranked in by_method.get(method, {}).items():
                for rank, nid in enumerate(ranked[:k], 1):
                    if (qid, nid) in known:
                        continue
                    r = rows.setdefault((qid, nid), {"qid": qid, "notice_id": nid, "found_by": []})
                    if model not in r["found_by"]:
                        r["found_by"].append(model)
                    r[f"rank_{model}_{method}"] = rank
    return sorted(rows.values(), key=lambda r: (r["qid"], r["notice_id"]))


def cmd_augment(a) -> int:
    """판정 보강(모델 편향 줄이기). pool: 네 모델이 찾은 판정 없는 쌍 → judge: A/B 판정(외부 API) → qrels: 기존 qrels + 새 판정.
    기존 qrels 폴더(v1_1)는 건드리지 않고 --out 폴더에만 쓴다."""
    root = Path(a.data_root).resolve() if a.data_root else ROOT
    sys.path.insert(0, str(ROOT / "tools"))
    _use_data_root(root)
    import retrieval_eval as rev
    base = Path(a.qrels_dir) if a.qrels_dir else root / "data/eval/retrieval/v1_1"
    out = Path(a.out) if a.out else root / "data/eval/retrieval/v1_2_embed"
    out.mkdir(parents=True, exist_ok=True)
    base_rows = _jsonl(base / "qrels.jsonl")
    pool_p, log_p = out / "pool_new.jsonl", out / "judge_log.jsonl"
    if a.step == "pool":
        from graphrag.engine import Engine
        e = Engine()
        queries = [q for q in _jsonl(CACHE / "queries.jsonl") if q["kind"] == "normal" and (not a.qids or q["qid"].startswith(a.qids))]
        keys = [k for k in MODELS if (CACHE / k / "meta.json").exists() and not MODELS[k].get("reference_only")
                and (not a.models or k in a.models.split(","))]
        rankings = {}
        if a.with_bm25:  # v1 풀처럼 BM25 상위도 넣는다(새 질의는 판정이 하나도 없어서 필요하다)
            open_ids = {n["notice_id"] for n in e.notices if e.is_open(n)}
            bm = {q["qid"]: [n for n, _ in rev.notice_rank(e.bm25.search(q["query"], open_ids, top=200), a.k_dense)] for q in queries}
            rankings["bm25"] = {"dense": bm}
        for key in keys:
            dense_fn, hybrid_fn, _ = model_retrievers(e, key, CACHE, _jsonl(CACHE / "queries.jsonl"))
            rankings[key] = {m: {q["qid"]: [n for n, _ in rev.notice_rank(fn(q["query"]), a.k_dense)] for q in queries}
                             for m, fn in (("dense", dense_fn), ("hybrid_rrf", hybrid_fn))}
        known = {(r["qid"], r["notice_id"]) for r in base_rows}
        rows = unjudged_pairs(rankings, known, a.k_dense, a.k_hybrid)
        (pool_p).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        by_model = {k: sum(k in r["found_by"] for r in rows) for k in keys}
        print(f"판정 없는 새 쌍 {len(rows)}(질의 {len({r['qid'] for r in rows})}), 모델별 {by_model} → {pool_p}")
        return 0
    if a.step == "judge":
        from silver_labels import load_key
        key = load_key()
        if not key:
            print("OPEN_API 키가 없다", file=sys.stderr)
            return 1
        client, summ = rev.Judge(key, a.judge_model), rev.summaries()
        qtext = {q["qid"]: q["query"] for q in _jsonl(CACHE / "queries.jsonl")}
        by_q: dict[str, list[str]] = {}
        for r in _jsonl(pool_p):
            by_q.setdefault(r["qid"], []).append(r["notice_id"])
        log = _jsonl(log_p)
        done = {(j["qid"], j["notice_id"], j["pass"]) for r in log for j in r["rows"]}
        jobs = []
        for q, nids in by_q.items():
            for pz in ("A", "B"):
                todo = [n for n in nids if (q, n, pz) not in done]
                for i in range(0, len(todo), a.chunk):  # 한 번에 너무 많이 묻지 않는다
                    jobs.append((q, pz, todo[i:i + a.chunk]))
        print(f"판정 묶음 {len(jobs)}, 쌍 {sum(len(t) for *_, t in jobs)}", flush=True)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for f in [ex.submit(rev.judge_one, client, q, qtext[q], t, summ, pz) for q, pz, t in jobs]:
                try:
                    r = f.result()
                except Exception as exc:  # noqa: BLE001 — 실패한 묶음은 다음 실행에서 다시 묻는다
                    print("실패:", exc, flush=True)
                    continue
                log.append(r)
                print(f"{r['qid']}/{r['pass']}: {len(r['rows'])}/{r['asked']} ({r['seconds']}s)", flush=True)
                log_p.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in log), encoding="utf-8", newline="\n")
        return 0
    rows, stats = rev.augment_qrels(base_rows, _jsonl(log_p), {})
    have = {(b["qid"], b["notice_id"]) for b in base_rows}
    for r in rows:
        if (r["qid"], r["notice_id"]) not in have:
            r["added_in"] = "v1.2-embed"
    log = _jsonl(log_p)
    stats["judge"] = {"model": a.judge_model, "calls": len(log), "pairs_asked": sum(r["asked"] for r in log),
                      "prompt_tokens": sum(r["usage"].get("prompt_tokens") or 0 for r in log),
                      "completion_tokens": sum(r["usage"].get("completion_tokens") or 0 for r in log)}
    (out / "qrels.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    _write_json(out / "qrels_stats.json", {"measured_at": date.today().isoformat(), "base": str(base / "qrels.jsonl"), **stats})
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def mlflow_runs(result: dict) -> list[dict]:
    """evaluate 결과 → MLflow run 목록(모델 × dense·hybrid). 원문은 넣지 않고 지표·설정만."""
    runs = []
    for key, m in result["models"].items():
        r, meta = m.get("retrieval"), m.get("meta") or {}
        if not r:
            continue
        for method in ("dense", "hybrid_rrf"):
            x = r[method]
            diff = x.get("ndcg@10_diff_vs_openai") or {}
            metrics = {k.replace("@", "_at_"): x[k] for k in ("recall@5", "ndcg@10", "mrr", "recall@5_strict", "unjudged@10") if x.get(k) is not None}
            if diff:
                metrics.update({"ndcg_at_10_diff_vs_openai": diff["mean"], "ndcg_diff_ci_low": diff["ci95"][0], "ndcg_diff_ci_high": diff["ci95"][1],
                                "wins_vs_openai": diff["wins"], "losses_vs_openai": diff["losses"]})
            lat = (meta.get("query_latency") or {}).get("default") or {}
            if lat:
                metrics.update({"query_latency_median_ms": lat["median_ms"], "query_latency_p95_ms": lat["p95_ms"]})
            if meta.get("docs_per_second"):
                metrics["docs_per_second"] = meta["docs_per_second"]
            runs.append({"name": f"{key}-{method}",
                         "params": {"model": key, "model_id": m["model_id"], "method": method, "dim": meta.get("dim"), "device": meta.get("device", "api"),
                                    "license": m["license"], "chunks": meta.get("chunks"), "qrels": Path(result["qrels"]).parent.name,
                                    "normal_queries": x["normal_queries"]},
                         "metrics": metrics, "tags": {"suite": "embedding_compare", "baseline_role": "baseline" if key == "openai-3-small" else "candidate"}})
    return runs


def cmd_log_mlflow(a) -> int:
    result = json.loads(Path(a.result).read_text(encoding="utf-8"))
    runs = mlflow_runs(result)
    if a.dry_run:
        print(json.dumps(runs, ensure_ascii=False, indent=1))
        return 0
    import mlflow
    mlflow.set_tracking_uri(a.tracking_uri)
    mlflow.set_experiment(a.experiment)
    for r in runs:
        with mlflow.start_run(run_name=r["name"]):
            mlflow.log_params(r["params"])
            mlflow.log_metrics(r["metrics"])
            mlflow.set_tags({**r["tags"], "measured_at": result["measured_at"]})
    print(f"MLflow run {len(runs)}개 → {a.tracking_uri} / {a.experiment}")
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
    em.add_argument("--device", default="cpu", help="cpu | cuda (GPU 서버)")
    em.add_argument("--allow-download", action="store_true", help="HF 캐시에 없으면 내려받는다(GPU 서버용)")
    ag = sub.add_parser("augment", help="판정 보강: pool → judge(외부 API) → qrels")
    ag.add_argument("step", choices=("pool", "judge", "qrels"))
    ag.add_argument("--data-root", default=None)
    ag.add_argument("--qrels-dir", default=None, help="기존 qrels 폴더(기본 data/eval/retrieval/v1_1, 읽기만)")
    ag.add_argument("--out", default=None, help="보강 qrels 폴더(기본 data/eval/retrieval/v1_2_embed)")
    ag.add_argument("--models", default=None)
    ag.add_argument("--k-dense", type=int, default=20)
    ag.add_argument("--k-hybrid", type=int, default=10)
    ag.add_argument("--with-bm25", action="store_true", help="BM25 상위 k-dense도 풀에 넣는다")
    ag.add_argument("--qids", default=None, help="이 질의 접두어만(예: S)")
    ag.add_argument("--workers", type=int, default=6)
    ag.add_argument("--chunk", type=int, default=25, help="판정 한 번에 묻는 후보 수")
    ag.add_argument("--judge-model", default="gpt-6-luna")
    lm = sub.add_parser("log-mlflow", help="evaluate 결과 JSON을 MLflow run(모델 × 방식)으로 남긴다")
    lm.add_argument("result")
    lm.add_argument("--tracking-uri", default=os.environ.get("MLFLOW_TRACKING_URI", "sqlite:///data/mlflow/mlflow.db"))
    lm.add_argument("--experiment", default="embedding_compare")
    lm.add_argument("--dry-run", action="store_true")
    eq = sub.add_parser("embed-queries", help="질의 벡터만 다시 만든다(문서 벡터 유지)")
    eq.add_argument("--model", required=True, choices=list(MODELS))
    eq.add_argument("--device", default="cpu")
    eq.add_argument("--allow-download", action="store_true")
    eq.add_argument("--env-file", default=None)
    sub.add_parser("add-sentence-queries", help="문장형 평가 질의 v2를 캐시 queries.jsonl에 더한다")
    rc = sub.add_parser("rrf-cv", help="RRF 가중치·k 격자를 교차검증으로 고른다")
    rc.add_argument("--data-root", default=None)
    rc.add_argument("--qrels-dir", required=True)
    rc.add_argument("--models", default=None)
    rc.add_argument("--folds", type=int, default=5)
    rc.add_argument("--repeats", type=int, default=20)
    rc.add_argument("--out", default=None)
    ev = sub.add_parser("evaluate")
    ev.add_argument("--data-root", default=None)
    ev.add_argument("--qrels-dir", default=None, help="기본 <data-root>/data/eval/retrieval/v1_1")
    ev.add_argument("--models", default=None, help="쉼표로 고른 모델만")
    ev.add_argument("--out", default=None)
    sub.add_parser("status")
    sub.add_parser("tokens")
    a = ap.parse_args(argv)
    return {"export": cmd_export, "embed": cmd_embed, "evaluate": cmd_evaluate, "rrf-cv": cmd_rrf_cv, "status": cmd_status, "tokens": cmd_tokens,
            "augment": cmd_augment, "log-mlflow": cmd_log_mlflow, "embed-queries": cmd_embed_queries,
            "add-sentence-queries": cmd_add_sentence_queries}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
