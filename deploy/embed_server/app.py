"""CPU 임베딩 서버: OpenAI 호환 /v1/embeddings를 sentence-transformers로 낸다.

운영 API(agent/rag/embedder.py Embedder)가 질의·새 청크를 임베딩할 때 부른다. 파인튜닝 EmbeddingGemma 2
(blanden77/jiwongak-embeddinggemma-2-ft-nat)를 운영 서버(t3.medium) CPU에서 돌리려고 만들었다(ADR-1 8·12절).

- 접두어는 붙이지 않는다. 호출하는 쪽(Embedder)이 모델별 접두어(config/models.yaml)를 붙여 보낸다
- CPU에서는 fp32로 올린다. 공개 원본은 기본이 bf16이라 명시해야 한다(EXP_CPU임베딩_속도측정 3.1)
- 요청은 한 번에 하나씩 처리한다(메모리 상한을 지키려고). 질의 하나는 t3.medium에서 약 0.3초
- 벡터는 L2 정규화해서 낸다. openai 파이썬 클라이언트가 기본으로 요청하는 base64 형식도 지원한다

환경변수
  EMBED_SERVE_MODEL   모델 폴더 경로나 HF 이름(비공개면 HF_TOKEN 필요). 기본 /models/ft-nat
  EMBED_SERVED_NAME   응답의 model 이름이자 받아들이는 이름. 기본 blanden77/jiwongak-embeddinggemma-2-ft-nat
  EMBED_MAX_SEQ       최대 토큰 길이. 기본 2048(색인을 만들 때와 같게)
  EMBED_BATCH         내부 묶음 크기. 기본 8
  EMBED_THREADS       torch 스레드 수. 비우면 torch 기본
  EMBED_MAX_INPUTS    요청 하나에 받는 문장 수 상한. 기본 256
  EMBED_SERVER_KEY    주면 Authorization: Bearer 값을 검사한다
  EMBED_TEXT_ONLY     1이면 비전·오디오 설정을 빼고 텍스트 부분만 올린다(공개 원본 google/embeddinggemma-2용)

실행: uvicorn deploy.embed_server.app:app --host 0.0.0.0 --port 8080   (저장소 루트에서)
"""
from __future__ import annotations

import base64
import hmac
import os
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

MODEL_SRC = os.environ.get("EMBED_SERVE_MODEL", "/models/ft-nat")
SERVED_NAME = os.environ.get("EMBED_SERVED_NAME", "blanden77/jiwongak-embeddinggemma-2-ft-nat")
MAX_SEQ = int(os.environ.get("EMBED_MAX_SEQ", "2048"))
BATCH = int(os.environ.get("EMBED_BATCH", "8"))
THREADS = os.environ.get("EMBED_THREADS", "")
MAX_INPUTS = int(os.environ.get("EMBED_MAX_INPUTS", "256"))
MAX_TEXT_CHARS = 8000  # Embedder는 2,000자 + 접두어를 보낸다. 넘치는 입력은 잘라서 메모리를 지킨다
SERVER_KEY = os.environ.get("EMBED_SERVER_KEY") or None
TEXT_ONLY = os.environ.get("EMBED_TEXT_ONLY", "").lower() in ("1", "true", "yes")

state: dict = {"model": None, "dim": None, "loaded_at": None, "load_s": None}
_lock = threading.Lock()


def load_model():
    import torch
    from sentence_transformers import SentenceTransformer

    if THREADS:
        torch.set_num_threads(int(THREADS))
    kw = {"config_kwargs": {"vision_config": None, "audio_config": None}} if TEXT_ONLY else {}
    t0 = time.time()
    m = SentenceTransformer(MODEL_SRC, device="cpu", model_kwargs={"torch_dtype": torch.float32}, **kw)
    m.max_seq_length = MAX_SEQ
    m.eval()
    # 첫 요청이 3초 넘게 걸리지 않게 미리 한 번 돌린다(2026-12-08 운영 서버: 첫 질의 3.5초, 다음부터 0.3초)
    m.encode(["warmup"], normalize_embeddings=True)
    state.update(model=m, dim=len(m.encode(["x"])[0]),
                 loaded_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), load_s=round(time.time() - t0, 1))


@asynccontextmanager
async def lifespan(_app):
    if state["model"] is None and os.environ.get("EMBED_SKIP_LOAD") != "1":
        await run_in_threadpool(load_model)
    yield


app = FastAPI(title="jiwongak embedding server (OpenAI compatible)", lifespan=lifespan)


class EmbeddingRequest(BaseModel):
    input: str | list[str]
    model: str | None = None
    dimensions: int | None = None
    encoding_format: str | None = None  # float | base64


def _auth(authorization: str | None) -> None:
    if SERVER_KEY is None:
        return
    want = f"Bearer {SERVER_KEY}"
    if not authorization or not hmac.compare_digest(authorization.encode(), want.encode()):
        raise HTTPException(401, "invalid api key")


def _encode(texts: list[str]):
    import numpy as np

    with _lock:  # 한 번에 하나씩: 동시 요청이 몰려도 메모리가 늘지 않게
        vec = state["model"].encode(texts, batch_size=BATCH, normalize_embeddings=True, convert_to_numpy=True,
                                    show_progress_bar=False)
    vec = np.asarray(vec, dtype=np.float32)
    if not np.isfinite(vec).all():
        raise ValueError("non-finite embedding")
    return vec


@app.get("/health")
def health():
    if state["model"] is None:
        raise HTTPException(503, "model not loaded")
    return {"status": "ok", "model": SERVED_NAME, "dim": state["dim"], "max_seq": MAX_SEQ,
            "loaded_at": state["loaded_at"], "load_s": state["load_s"]}


@app.get("/v1/models")
def models(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return {"object": "list", "data": [{"id": SERVED_NAME, "object": "model", "owned_by": "jiwongak"}]}


@app.post("/v1/embeddings")
async def embeddings(req: EmbeddingRequest, authorization: str | None = Header(default=None)):
    _auth(authorization)
    if state["model"] is None:
        raise HTTPException(503, "model not loaded")
    if req.model and req.model != SERVED_NAME:
        raise HTTPException(404, f"model not served: {req.model}")
    texts = [req.input] if isinstance(req.input, str) else list(req.input)
    if not texts:
        raise HTTPException(400, "empty input")
    if len(texts) > MAX_INPUTS:
        raise HTTPException(413, f"too many inputs (max {MAX_INPUTS})")
    if not all(isinstance(t, str) for t in texts):
        raise HTTPException(400, "input must be strings")
    if req.dimensions is not None and req.dimensions != state["dim"]:
        raise HTTPException(400, f"dimensions must be {state['dim']}")
    fmt = req.encoding_format or "float"
    if fmt not in ("float", "base64"):
        raise HTTPException(400, "encoding_format must be float or base64")
    texts = [t[:MAX_TEXT_CHARS] or " " for t in texts]
    try:
        vec = await run_in_threadpool(_encode, texts)
    except ValueError as e:
        raise HTTPException(500, str(e)) from e
    data = []
    for i, v in enumerate(vec):
        emb = base64.b64encode(v.astype("<f4").tobytes()).decode("ascii") if fmt == "base64" else v.tolist()
        data.append({"object": "embedding", "index": i, "embedding": emb})
    return {"object": "list", "data": data, "model": SERVED_NAME, "usage": {"prompt_tokens": 0, "total_tokens": 0}}
