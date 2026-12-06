"""임베딩 파인튜닝(ADR-1 v0.2 다음 단계): EmbeddingGemma 2를 공고 청크 합성 질의로 도메인 적응한다.

단계(GPU 서버에서 돈다. 말뭉치는 tools/embedding_compare.py export의 corpus.jsonl·queries.jsonl을 쓴다)
  python tools/embedding_finetune.py sample   --per-notice 4             # 학습용 청크 고르기(공고 단위로 학습·검증 분리)
  python tools/embedding_finetune.py generate --base-url http://localhost:8000/v1 --model Qwen/...  # 청크마다 합성 질의 2개
  python tools/embedding_finetune.py mine     --base <기본 모델>          # 기본 모델 상위 결과에서 hard negative 고르기
  python tools/embedding_finetune.py train    --base google/embeddinggemma-2 --out models/embeddinggemma-2-ft
  python tools/embedding_finetune.py hf-push  [--repo 이름]   # 데이터를 HF 비공개 데이터셋에 올린다(HF_TOKEN: 환경 변수 또는 .env)
  python tools/embedding_finetune.py hf-pull  [--repo 이름]   # 새 Pod에서 내려받아 train부터 이어 간다

평가 누수 막기
- 검색 평가 질의(queries.jsonl, 일반 40·부정 8)와 그 판정은 학습에 쓰지 않는다.
- 합성 질의가 평가 질의와 같거나(공백 무시) 글자 2-gram 자카드가 LEAK_JACCARD 이상이면 버린다. mine 단계에서 기본 모델로
  평가 질의와 코사인이 LEAK_COSINE 이상인 것도 버린다. 버린 수는 stats에 남긴다.
- 말뭉치(모집 중 공고 청크)는 평가 대상과 같다. 운영도 같은 공고를 검색하므로 도메인 적응으로 보고, 이 점을 결과에 적는다.

hard negative: 기본 모델로 합성 질의를 검색해 NEG_RANK_FROM~NEG_RANK_TO 순위 안에서 정답과 다른 공고의 청크를 고른다.
(처음엔 상위 50까지만 봤더니 기본 모델이 정답을 낮게 매긴 질의의 절반이 오답을 못 찾아 빠졌다. 그래서 200까지 본다.)
점수가 정답 점수의 NEG_MAX_RATIO 이상이면 사실상 정답일 수 있어(거짓 오답) 건너뛴다.

API 키는 VLLM_API_KEY 환경 변수에서 읽고(없으면 /proc/1/environ, RunPod 컨테이너), 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("EMBED_COMPARE_DIR") or ROOT / "data/eval/embedding_compare")
WORK = Path(os.environ.get("EMBED_FT_DIR") or ROOT / "data/eval/embedding_finetune")
QUERY_PREFIX, DOC_PREFIX = "task: search result | query: ", "title: none | text: "
LEAK_JACCARD = 0.6
LEAK_COSINE = 0.9
NEG_RANK_FROM, NEG_RANK_TO, NEG_MAX_RATIO = 5, 200, 0.95
MIN_CHARS = 80
VAL_SHARE = 0.1

GEN_SYSTEM = (
    "너는 한국 정부·지자체 지원사업 검색 서비스의 사용자 질의를 만든다. 주어진 공고 조각을 찾으려는 창업자·중소기업 담당자가 "
    "검색창에 칠 법한 질의를 만든다. 공고 제목을 그대로 베끼지 말고, 기관명·연도·공고번호는 넣지 않는다. "
    'JSON {"queries": ["키워드형 질의(2~6단어)", "자연어 질의(한 문장)"]}만 답한다.'
)


GEN_SYSTEM_NATURAL = (
    "너는 한국 정부·지자체 지원사업 검색 서비스의 사용자 질의를 만든다. 주어진 공고 조각이 답이 되는 사용자를 떠올리고, "
    "그 사람이 자기 상황과 필요를 말하듯 쓴 문장형 질의 2개를 만든다. 공고 본문의 고유한 단어(사업명·제도명·인증명 등)를 "
    "그대로 쓰지 말고 일상어로 풀어 쓴다. 기관명·연도·공고번호는 넣지 않는다. 각 질의는 15~60자 한 문장이다. "
    "예) 본문이 '수출바우처 해외마케팅 지원'이면 → '해외에 제품을 팔고 싶은데 홍보나 마케팅 비용을 도와주는 곳이 있나요?' "
    'JSON {"queries": ["문장형 질의", "문장형 질의"]}만 답한다.'
)


def _syn_path(tag: str) -> Path:
    return WORK / f"synthetic{'_' + tag if tag else ''}.jsonl"


def _trip_path(tag: str) -> Path:
    return WORK / f"triplets{'_' + tag if tag else ''}.jsonl"


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _write_jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def split_of(notice_id: str, val_share: float = VAL_SHARE) -> str:
    """공고 ID 해시로 학습·검증을 나눈다(같은 공고의 청크는 같은 쪽)."""
    h = int(hashlib.sha1(notice_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "val" if h < val_share else "train"


def sample_chunks(corpus: list[dict], per_notice: int, seed: int = 0) -> list[dict]:
    """공고마다 너무 짧지 않은 청크를 최대 per_notice개. 섹션(chunk_id의 # 뒤 이름)이 겹치지 않게 먼저 고른다."""
    rng = random.Random(seed)
    by_notice: dict[str, list[dict]] = defaultdict(list)
    for c in corpus:
        if len(c["text"].strip()) >= MIN_CHARS:
            by_notice[c["notice_id"]].append(c)
    out = []
    for nid in sorted(by_notice):
        cs = by_notice[nid][:]
        rng.shuffle(cs)
        seen, first, rest = set(), [], []
        for c in cs:
            sec = c["chunk_id"].split("#", 1)[-1].split(":", 1)[0]
            (rest if sec in seen else first).append(c)
            seen.add(sec)
        for c in (first + rest)[:per_notice]:
            out.append({"chunk_id": c["chunk_id"], "notice_id": nid, "split": split_of(nid)})
    return out


def _norm(t: str) -> str:
    return re.sub(r"\s+", "", t)


def _bigrams(t: str) -> set[str]:
    t = _norm(t)
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def leak_score(q: str, eval_queries: list[str]) -> float:
    """평가 질의와의 최대 글자 2-gram 자카드(같으면 1.0)."""
    a, best = _bigrams(q), 0.0
    for e in eval_queries:
        if _norm(e) == _norm(q):
            return 1.0
        b = _bigrams(e)
        best = max(best, len(a & b) / len(a | b))
    return best


def parse_queries(text: str) -> list[str]:
    """모델 답 → 질의 목록. JSON이 아니거나 형식이 틀리면 빈 목록. 너무 짧거나 긴 질의는 버린다."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return []
    try:
        qs = json.loads(m.group(0)).get("queries") or []
    except (json.JSONDecodeError, AttributeError):
        return []
    return [q.strip() for q in qs if isinstance(q, str) and 4 <= len(q.strip()) <= 80][:2]


def pick_negative(ranked: list[tuple[str, str, float]], pos_notice: str, pos_score: float) -> str | None:
    """ranked: (chunk_id, notice_id, 점수) 내림차순. 정답 공고가 아니고 너무 가깝지 않은 NEG_RANK_FROM~TO 순위의 첫 청크."""
    for cid, nid, s in ranked[NEG_RANK_FROM - 1:NEG_RANK_TO]:
        if nid != pos_notice and s < pos_score * NEG_MAX_RATIO:
            return cid
    return None


def _api_key() -> str:
    k = os.environ.get("VLLM_API_KEY")
    if k:
        return k
    try:
        for kv in Path("/proc/1/environ").read_bytes().split(b"\0"):
            if kv.startswith(b"VLLM_API_KEY="):
                return kv.split(b"=", 1)[1].decode()
    except OSError:
        pass
    return "EMPTY"


# ---------- 명령 ----------

def cmd_sample(a) -> int:
    corpus = _jsonl(CACHE / "corpus.jsonl")
    rows = sample_chunks(corpus, a.per_notice, a.seed)
    _write_jsonl(WORK / "sample.jsonl", rows)
    n = defaultdict(int)
    for r in rows:
        n[r["split"]] += 1
    print(f"청크 {len(rows)}(학습 {n['train']}, 검증 {n['val']}), 공고 {len({r['notice_id'] for r in rows})} → {WORK / 'sample.jsonl'}")
    return 0


def cmd_generate(a) -> int:
    from concurrent.futures import ThreadPoolExecutor

    from openai import OpenAI
    client = OpenAI(base_url=a.base_url, api_key=_api_key(), timeout=120)
    text = {c["chunk_id"]: c["text"] for c in _jsonl(CACHE / "corpus.jsonl")}
    eval_q = [q["query"] for q in _jsonl(CACHE / "queries.jsonl")]
    out_p = _syn_path(a.tag)
    system = GEN_SYSTEM_NATURAL if a.style == "natural" else GEN_SYSTEM
    done = {r["chunk_id"] for r in _jsonl(out_p)}
    todo = [r for r in _jsonl(WORK / "sample.jsonl") if r["chunk_id"] not in done]
    print(f"생성할 청크 {len(todo)}(이미 {len(done)})", flush=True)

    def one(r):
        for attempt in range(3):
            try:
                resp = client.chat.completions.create(
                    model=a.model, temperature=0.7, max_tokens=200,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": text[r["chunk_id"]][:1500]}],
                    extra_body={"chat_template_kwargs": {"enable_thinking": False}})
                return r, parse_queries(resp.choices[0].message.content or ""), resp.usage
            except Exception:  # noqa: BLE001 — 잠깐 실패면 다시
                time.sleep(2 * (attempt + 1))
        return r, [], None

    rows, stats, t0 = _jsonl(out_p), defaultdict(int), time.perf_counter()
    with ThreadPoolExecutor(max_workers=a.workers) as ex, out_p.open("a", encoding="utf-8", newline="\n") as f:
        for i, (r, qs, usage) in enumerate(ex.map(one, todo), 1):
            stats["failed"] += not qs
            if usage:
                stats["prompt_tokens"] += usage.prompt_tokens
                stats["completion_tokens"] += usage.completion_tokens
            for q in qs:
                ls = leak_score(q, eval_q)
                row = {**r, "query": q, "leak_jaccard": round(ls, 3)}
                if ls >= LEAK_JACCARD:
                    stats["dropped_leak_jaccard"] += 1
                    row["dropped"] = "leak_jaccard"
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                rows.append(row)
            if i % 200 == 0:
                f.flush()
                print(f"{i}/{len(todo)} {time.perf_counter() - t0:.0f}s", flush=True)
    stats.update({"chunks": len(todo), "queries": sum(1 for r in rows if not r.get("dropped")), "seconds": round(time.perf_counter() - t0, 1),
                  "model": a.model})
    stats["style"] = a.style
    _write_json(WORK / f"generate_stats{'_' + a.tag if a.tag else ''}.json", dict(stats))
    print(json.dumps(dict(stats), ensure_ascii=False))
    return 0


def _load_model(name: str, device: str = "cuda"):
    import torch
    from sentence_transformers import SentenceTransformer
    kw = {}
    if not Path(name).exists() and "embeddinggemma" in name:  # 허브 원본은 텍스트 탑만 올린다. 저장한 파인튜닝 모델은 이미 텍스트 전용
        kw["config_kwargs"] = {"vision_config": None, "audio_config": None}
    return SentenceTransformer(name, device=device, model_kwargs={"torch_dtype": torch.float32}, **kw)


def _encode(model, texts: list[str], prefix: str, batch: int = 64):
    import torch
    with torch.autocast("cuda", dtype=torch.bfloat16):
        return model.encode([prefix + t for t in texts], batch_size=batch, normalize_embeddings=True, convert_to_numpy=True,
                            show_progress_bar=False).astype("float32")


def cmd_mine(a) -> int:
    import numpy as np
    corpus = _jsonl(CACHE / "corpus.jsonl")
    ids, nids = [c["chunk_id"] for c in corpus], [c["notice_id"] for c in corpus]
    syn = [r for r in _jsonl(_syn_path(a.tag)) if not r.get("dropped")]
    model = _load_model(a.base)
    vec_p = CACHE / a.base_vectors / "vectors.npy" if a.base_vectors else None
    if vec_p and vec_p.exists() and json.loads((CACHE / a.base_vectors / "ids.json").read_text(encoding="utf-8")) == ids:
        dv = np.load(vec_p).astype("float32")
    else:
        dv = _encode(model, [c["text"] for c in corpus], DOC_PREFIX)
    qv = _encode(model, [r["query"] for r in syn], QUERY_PREFIX)
    ev = _encode(model, [q["query"] for q in _jsonl(CACHE / "queries.jsonl")], QUERY_PREFIX)
    leak = (qv @ ev.T).max(axis=1)
    pos_idx = {cid: i for i, cid in enumerate(ids)}
    out, st = [], defaultdict(int)
    for k, r in enumerate(syn):
        if leak[k] >= LEAK_COSINE:
            st["dropped_leak_cosine"] += 1
            continue
        s = dv @ qv[k]
        top = np.argsort(-s)[:NEG_RANK_TO]
        ranked = [(ids[i], nids[i], float(s[i])) for i in top]
        pos_s = float(s[pos_idx[r["chunk_id"]]])
        neg = pick_negative(ranked, r["notice_id"], pos_s)
        st["pos_in_top10"] += any(n == r["notice_id"] for _, n, _ in ranked[:10])
        if neg is None:
            st["no_negative"] += 1
            continue
        out.append({**r, "negative_chunk_id": neg, "pos_score": round(pos_s, 4), "leak_cosine": round(float(leak[k]), 3)})
    _write_jsonl(_trip_path(a.tag), out)
    st.update({"synthetic": len(syn), "triplets": len(out), "train": sum(r["split"] == "train" for r in out), "val": sum(r["split"] == "val" for r in out),
               "base_pos_in_top10_share": round(st["pos_in_top10"] / max(1, len(syn)), 4)})
    _write_json(WORK / f"mine_stats{'_' + a.tag if a.tag else ''}.json", dict(st))
    print(json.dumps(dict(st), ensure_ascii=False))
    return 0


def ir_evaluator(rows: list[dict], text: dict[str, str], name: str):
    """검증 합성 질의 → 정답 청크(같은 공고의 모든 청크를 정답으로) IR 평가기. 말뭉치는 검증 공고 청크 + 오답 청크."""
    try:
        from sentence_transformers.sentence_transformer.evaluation import InformationRetrievalEvaluator
    except ImportError:
        from sentence_transformers.evaluation import InformationRetrievalEvaluator
    by_notice = defaultdict(set)
    for cid in text:
        by_notice[cid.split("#", 1)[0]].add(cid)
    queries = {f"q{i}": r["query"] for i, r in enumerate(rows)}
    rel = {f"q{i}": by_notice[r["notice_id"]] & set(text) or {r["chunk_id"]} for i, r in enumerate(rows)}
    return InformationRetrievalEvaluator(queries=queries, corpus=text, relevant_docs=rel, name=name, query_prompt=QUERY_PREFIX,
                                         corpus_prompt=DOC_PREFIX, ndcg_at_k=[10], accuracy_at_k=[1, 10], precision_recall_at_k=[10],
                                         mrr_at_k=[10], map_at_k=[10], show_progress_bar=False, batch_size=64)


def freeze_token_embeddings(model) -> int:
    """입력 토큰 임베딩 표(get_input_embeddings)만 학습에서 뺀다. 고정한 파라미터 수를 돌려준다."""
    n = 0
    for mod in model.modules():
        get = getattr(mod, "get_input_embeddings", None)
        if callable(get):
            emb = get()
            if emb is not None:
                for prm in emb.parameters():
                    if prm.requires_grad:
                        prm.requires_grad = False
                        n += prm.numel()
                break
    return n


def cmd_train(a) -> int:
    from datasets import Dataset
    try:
        from sentence_transformers import SentenceTransformerTrainer, SentenceTransformerTrainingArguments
        from sentence_transformers.sentence_transformer.losses import CachedMultipleNegativesRankingLoss
        from sentence_transformers.sentence_transformer.training_args import BatchSamplers
    except ImportError:
        from sentence_transformers import SentenceTransformerTrainer, SentenceTransformerTrainingArguments
        from sentence_transformers.losses import CachedMultipleNegativesRankingLoss
        from sentence_transformers.training_args import BatchSamplers
    corpus = _jsonl(CACHE / "corpus.jsonl")
    text = {c["chunk_id"]: c["text"] for c in corpus}
    trip = _jsonl(_trip_path(a.tag))
    tr = [r for r in trip if r["split"] == "train"]
    va = [r for r in trip if r["split"] == "val"][: a.val_max]
    random.Random(0).shuffle(tr)
    ds = Dataset.from_dict({"anchor": [r["query"] for r in tr], "positive": [text[r["chunk_id"]] for r in tr],
                            "negative": [text[r["negative_chunk_id"]] for r in tr]})
    val_notices = {r["notice_id"] for r in va}
    val_corpus = {cid: t for cid, t in text.items() if cid.split("#", 1)[0] in val_notices}
    val_corpus.update({r["negative_chunk_id"]: text[r["negative_chunk_id"]] for r in va})
    rng = random.Random(1)
    for cid in rng.sample(sorted(text), min(a.val_distractors, len(text))):  # 검증 말뭉치를 넓혀 쉬운 평가가 되지 않게
        val_corpus[cid] = text[cid]
    evaluator = ir_evaluator(va, val_corpus, "synthetic-val")
    model = _load_model(a.base)
    model.max_seq_length = a.max_seq_length
    if a.freeze_embeddings:
        frozen = freeze_token_embeddings(model)
        print(f"토큰 임베딩 표 고정: 파라미터 {frozen / 1e6:.0f}M", flush=True)
    before = evaluator(model)
    print("before", json.dumps({k: round(v, 4) for k, v in before.items()}), flush=True)
    args = SentenceTransformerTrainingArguments(
        output_dir=str(Path(a.out) / "checkpoints"), num_train_epochs=a.epochs, per_device_train_batch_size=a.batch,
        learning_rate=a.lr, warmup_ratio=0.1, bf16=True, batch_sampler=BatchSamplers.NO_DUPLICATES,
        prompts={"anchor": QUERY_PREFIX, "positive": DOC_PREFIX, "negative": DOC_PREFIX},
        eval_strategy="steps", eval_steps=a.eval_steps, save_strategy="no", logging_steps=10, report_to="none", seed=0)
    loss = CachedMultipleNegativesRankingLoss(model, mini_batch_size=a.mini_batch)
    t0 = time.perf_counter()
    trainer = SentenceTransformerTrainer(model=model, args=args, train_dataset=ds, loss=loss, evaluator=evaluator)
    trainer.train()
    after = evaluator(model)
    print("after", json.dumps({k: round(v, 4) for k, v in after.items()}), flush=True)
    model.save_pretrained(str(Path(a.out) / "final"))
    hist = [h for h in trainer.state.log_history if "loss" in h or any(k.endswith("ndcg@10") for k in h)]
    _write_json(Path(a.out) / "train_stats.json", {
        "base": a.base, "train_triplets": len(tr), "val_queries": len(va), "val_corpus": len(val_corpus), "epochs": a.epochs,
        "batch": a.batch, "mini_batch": a.mini_batch, "freeze_embeddings": a.freeze_embeddings, "tag": a.tag, "lr": a.lr, "max_seq_length": a.max_seq_length, "loss": "CachedMNRL + hard negative",
        "seconds": round(time.perf_counter() - t0, 1), "before": before, "after": after, "history": hist})
    return 0


HF_FILES_WORK = ("sample.jsonl", "synthetic.jsonl", "triplets.jsonl", "triplets_top50.jsonl", "generate_stats.json", "mine_stats.json",
                 "mine_stats_top50.json", "synthetic_natural.jsonl", "triplets_natural.jsonl", "generate_stats_natural.json",
                 "mine_stats_natural.json")
HF_FILES_CACHE = ("corpus.jsonl", "queries.jsonl", "corpus_meta.json")


def _hf_token() -> str | None:
    """HF_TOKEN 환경 변수, 없으면 저장소 .env의 HF_TOKEN만 읽는다(출력하지 않는다)."""
    if os.environ.get("HF_TOKEN"):
        return os.environ["HF_TOKEN"]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "HF_TOKEN" and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def cmd_hf_push(a) -> int:
    """학습 데이터(말뭉치·합성 질의·triplet·통계)를 HF 비공개 데이터셋 저장소에 올린다. Pod를 꺼도 다음에 hf-pull로 이어 간다."""
    from huggingface_hub import HfApi
    api = HfApi(token=_hf_token())
    repo = a.repo if "/" in a.repo else f"{api.whoami()['name']}/{a.repo}"
    api.create_repo(repo, repo_type="dataset", private=True, exist_ok=True)
    files = [(WORK / f, f) for f in HF_FILES_WORK if (WORK / f).exists()] + [(CACHE / f, f"corpus/{f}") for f in HF_FILES_CACHE if (CACHE / f).exists()]
    for local, remote in files:
        api.upload_file(path_or_fileobj=str(local), path_in_repo=remote, repo_id=repo, repo_type="dataset")
        print("올림", remote, flush=True)
    print(f"→ https://huggingface.co/datasets/{repo} (비공개, 파일 {len(files)}개)")
    return 0


def cmd_hf_pull(a) -> int:
    """hf-push로 올린 데이터를 WORK·CACHE로 내려받는다(새 Pod에서 train 전에)."""
    from huggingface_hub import HfApi, hf_hub_download
    tok = _hf_token()
    repo = a.repo if "/" in a.repo else f"{HfApi(token=tok).whoami()['name']}/{a.repo}"
    WORK.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    for f in HF_FILES_WORK + tuple(f"corpus/{x}" for x in HF_FILES_CACHE):
        dest = CACHE if f.startswith("corpus/") else WORK
        try:
            got = hf_hub_download(repo, f, repo_type="dataset", token=tok)
        except Exception as exc:  # noqa: BLE001 — 없는 선택 파일(top50 등)은 건너뛴다
            print("없음", f, type(exc).__name__)
            continue
        (dest / Path(f).name).write_bytes(Path(got).read_bytes())
        print("받음", f, "→", dest / Path(f).name, flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--per-notice", type=int, default=4)
    s.add_argument("--seed", type=int, default=0)
    g = sub.add_parser("generate")
    g.add_argument("--base-url", default="http://localhost:8000/v1")
    g.add_argument("--model", default="Qwen/Qwen3.5-35B-A3B-GPTQ-Int4")
    g.add_argument("--workers", type=int, default=24)
    g.add_argument("--tag", default="", help="출력 synthetic_<tag>.jsonl(기본 synthetic.jsonl)")
    g.add_argument("--style", choices=("mixed", "natural"), default="mixed", help="natural: 상황을 풀어 쓴 문장형(본문 단어 덜 겹치게)")
    m = sub.add_parser("mine")
    m.add_argument("--base", default="google/embeddinggemma-2")
    m.add_argument("--tag", default="", help="synthetic_<tag>.jsonl → triplets_<tag>.jsonl")
    m.add_argument("--base-vectors", default="embeddinggemma-2", help="embedding_compare 캐시의 기본 모델 벡터 폴더(있으면 문서 임베딩을 다시 하지 않는다)")
    t = sub.add_parser("train")
    t.add_argument("--base", default="google/embeddinggemma-2")
    t.add_argument("--out", default=str(WORK / "models/embeddinggemma-2-ft"))
    t.add_argument("--tag", default="", help="triplets_<tag>.jsonl로 학습")
    t.add_argument("--epochs", type=int, default=1)
    t.add_argument("--batch", type=int, default=128)
    t.add_argument("--mini-batch", type=int, default=16)
    t.add_argument("--lr", type=float, default=2e-5)
    t.add_argument("--max-seq-length", type=int, default=512)
    t.add_argument("--eval-steps", type=int, default=20)
    t.add_argument("--val-max", type=int, default=500)
    t.add_argument("--val-distractors", type=int, default=3000)
    t.add_argument("--freeze-embeddings", action="store_true", help="토큰 임베딩 표를 고정한다(GPU 메모리 절약, Gemma 어휘 262k라 약 200M)")
    for name in ("hf-push", "hf-pull"):
        h = sub.add_parser(name)
        h.add_argument("--repo", default="jiwongak-embedding-finetune", help="데이터셋 저장소(이름만 주면 토큰 주인 아래)")
    a = ap.parse_args(argv)
    return {"sample": cmd_sample, "generate": cmd_generate, "mine": cmd_mine, "train": cmd_train,
            "hf-push": cmd_hf_push, "hf-pull": cmd_hf_pull}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
