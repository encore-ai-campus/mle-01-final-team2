"""로컬 임베딩 모델(파인튜닝 EmbeddingGemma 2 등)로 운영 청크 전체를 다시 임베딩해 dense 색인을 만든다.

운영 색인(`data/index/dense_<모델>_<차원>/`)과 같은 파일 형식(vectors.npy float16, ids.json, sha.json, meta.json)을 쓴다.
운영 색인 폴더는 건드리지 않고 모델 이름이 다른 새 폴더를 만든다. 운영 전환(EMBED_MODEL 변경, 질의 쪽 접두어)은
ADR-1 8절대로 팀 검토 뒤 따로 한다.

단계
  1) export  (운영 서버 API 컨테이너 안, 또는 저장소 루트): 엔진이 쓰는 청크를 그대로 내보낸다
       docker exec -i jiwongak-prod-api-1 python - export --out /app/data/index/_reindex_chunks.jsonl < tools/reindex_local_embed.py
  2) embed   (GPU 서버. numpy·sentence-transformers만 있으면 된다. 저장소가 없어도 돈다)
       python reindex_local_embed.py embed --chunks chunks.jsonl --model blanden77/jiwongak-embeddinggemma-2-ft-nat --out out/
  3) install (저장소 루트): embed 결과를 운영과 같은 형식의 색인 폴더로 만든다(파일 해시 포함)
       python tools/reindex_local_embed.py install --src out/ --index-dir data/index

- 문서 앞에 모델 카드의 검색용 접두어(`title: none | text: `)를 붙인다. 질의 쪽은 `task: search result | query: `다
- 운영 Embedder와 같게 본문을 MAX_CHARS(2,000자)에서 자르고, 같은 해시(sha)를 남겨 나중에 바뀐 청크만 다시 임베딩할 수 있다
- EmbeddingGemma는 fp16에서 NaN이 나서 GPU에서는 bf16으로 돌린다(ADR-1 2절)
- HF 토큰(비공개 모델)은 HF_TOKEN 환경 변수에서 읽고 출력하지 않는다
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

MAX_CHARS = 2000  # agent/rag/embedder.py MAX_CHARS와 같아야 한다(install에서 확인)
DOC_PREFIX = "title: none | text: "
QUERY_PREFIX = "task: search result | query: "
DEFAULT_MODEL = "blanden77/jiwongak-embeddinggemma-2-ft-nat"


def text_sha(text: str) -> str:
    """agent/rag/dense.py sha()와 같은 식."""
    return hashlib.sha256(text[:MAX_CHARS].encode("utf-8")).hexdigest()[:16]


def cmd_export(a) -> int:
    root = Path(a.repo).resolve()
    sys.path.insert(0, str(root))
    from agent.rag import embedder as emb_mod
    from tools.graphrag.engine import Engine

    if emb_mod.MAX_CHARS != MAX_CHARS:
        print(f"MAX_CHARS 불일치: embedder {emb_mod.MAX_CHARS}, 이 도구 {MAX_CHARS}", file=sys.stderr)
        return 2
    eng = Engine()
    chunks = eng.chunks
    if a.open_only:
        open_ids = {n["notice_id"] for n in eng.notices if eng.is_open(n)}
        chunks = [c for c in chunks if c["notice_id"] in open_ids]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({"chunk_id": c["chunk_id"], "notice_id": c["notice_id"], "text": c["text"],
                                "sha": text_sha(c["text"])}, ensure_ascii=False) + "\n")
    info = {"chunks": len(chunks), "input_layer": eng.input_layer, "open_only": a.open_only,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    Path(str(out) + ".meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False))
    return 0


def cmd_embed(a) -> int:
    import numpy as np
    import torch
    from sentence_transformers import SentenceTransformer

    # splitlines()는 본문 안의 U+2028 등에서도 끊으므로 줄바꿈(\n)으로만 나눈다
    rows = [json.loads(x) for x in Path(a.chunks).read_text(encoding="utf-8").split("\n") if x.strip()]
    ids = [r["chunk_id"] for r in rows]
    if len(set(ids)) != len(ids):
        print("청크 ID 중복", file=sys.stderr)
        return 2
    texts = [DOC_PREFIX + r["text"][:MAX_CHARS] for r in rows]
    dtype = {"bf16": torch.bfloat16, "fp32": torch.float32}[a.dtype]
    kw = {"config_kwargs": {"vision_config": None, "audio_config": None}} if a.text_only else {}
    t0 = time.time()
    m = SentenceTransformer(a.model, device=a.device, model_kwargs={"torch_dtype": dtype}, **kw)
    m.max_seq_length = a.max_seq
    load_s = time.time() - t0
    # 길이순으로 묶어 패딩 낭비를 줄이고, 결과는 원래 순서로 되돌린다
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    t0 = time.time()
    vec = m.encode([texts[i] for i in order], batch_size=a.batch, normalize_embeddings=True, convert_to_numpy=True,
                   show_progress_bar=True)
    secs = time.time() - t0
    vec = np.asarray(vec, dtype=np.float32)
    mat = np.empty_like(vec)
    mat[order] = vec
    if not np.isfinite(mat).all():
        print("NaN/Inf 벡터가 있다(fp16이면 bf16으로)", file=sys.stderr)
        return 1
    norms = np.linalg.norm(mat, axis=1)
    if (norms < 0.5).any():
        print(f"노름이 0에 가까운 벡터 {(norms < 0.5).sum()}개", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "vectors.npy", mat.astype(np.float16), allow_pickle=False)
    (out / "ids.json").write_text(json.dumps(ids, ensure_ascii=False), encoding="utf-8")
    (out / "sha.json").write_text(json.dumps([r["sha"] for r in rows]), encoding="utf-8")
    info = {"model": a.model_name or a.model, "source_model": a.model, "dim": int(mat.shape[1]), "chunks": len(ids),
            "truncated": sum(len(r["text"]) > MAX_CHARS for r in rows), "max_chars": MAX_CHARS,
            "doc_prefix": DOC_PREFIX, "query_prefix": QUERY_PREFIX, "dtype": a.dtype, "max_seq": a.max_seq,
            "device": torch.cuda.get_device_name(0) if a.device.startswith("cuda") else a.device,
            "load_s": round(load_s, 1), "embed_s": round(secs, 1), "chunks_per_s": round(len(ids) / secs, 1),
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    (out / "embed_meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False))
    return 0


def index_name(model: str, dim: int) -> str:
    """agent/rag/embedder.py EmbedConfig.index_name과 같은 식."""
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in model)
    return f"dense_{safe}_{dim}"


def cmd_install(a) -> int:
    import numpy as np

    root = Path(a.repo).resolve()
    sys.path.insert(0, str(root))
    from agent.rag import dense

    src = Path(a.src)
    info = json.loads((src / "embed_meta.json").read_text(encoding="utf-8"))
    ids = json.loads((src / "ids.json").read_text(encoding="utf-8"))
    shas = json.loads((src / "sha.json").read_text(encoding="utf-8"))
    mat = np.load(src / "vectors.npy", allow_pickle=False)
    if info["max_chars"] != dense.MAX_CHARS:
        print("MAX_CHARS 불일치", file=sys.stderr)
        return 2
    if not (dense._valid_ids(ids) and dense._valid_vectors(mat, len(ids)) and len(shas) == len(ids)):
        print("embed 결과가 올바르지 않다", file=sys.stderr)
        return 1
    path = Path(a.index_dir) / index_name(info["model"], int(mat.shape[1]))
    if path.exists() and not a.overwrite:
        print(f"이미 있다: {path} (--overwrite)", file=sys.stderr)
        return 2
    meta = {"model": info["model"], "dim": int(mat.shape[1]), "chunks": len(ids), "embedded_now": len(ids),
            "truncated": info["truncated"], "max_chars": info["max_chars"], "built_at": info["built_at"],
            "doc_prefix": info["doc_prefix"], "query_prefix": info["query_prefix"],
            "source": {k: info[k] for k in ("source_model", "dtype", "max_seq", "device", "embed_s")}}
    meta = dense._save_index(path, mat, ids, shas, meta)
    if dense.DenseIndex.load(path) is None:
        print("저장한 색인을 다시 읽지 못했다", file=sys.stderr)
        return 1
    print(json.dumps({"index": str(path), **{k: meta[k] for k in ("model", "dim", "chunks")}}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("export")
    p.add_argument("--out", required=True)
    p.add_argument("--open-only", action="store_true")
    p.add_argument("--repo", default=".")
    p = sub.add_parser("embed")
    p.add_argument("--chunks", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--model-name", default="", help="색인 meta의 모델 이름(기본: --model)")
    p.add_argument("--device", default="cuda")
    p.add_argument("--dtype", choices=["bf16", "fp32"], default="bf16")
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--max-seq", type=int, default=2048)
    p.add_argument("--text-only", action="store_true", help="공개 원본(google/embeddinggemma-2)이면 켠다")
    p = sub.add_parser("install")
    p.add_argument("--src", required=True)
    p.add_argument("--index-dir", default="data/index")
    p.add_argument("--repo", default=".")
    p.add_argument("--overwrite", action="store_true")
    a = ap.parse_args(argv)
    return {"export": cmd_export, "embed": cmd_embed, "install": cmd_install}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
