"""검수 큐에 붙일 9B 파인튜닝 모델 조건 후보를 만든다(멘토링 2번 후속, 2026-12-17 사용자 결정·팀 검토 전).

- 대상: 모집 중이고 본문 검수가 안 된 공고. 검수 큐와 같은 원문(`requirement_review_queue.compose_source`, 자격·제외 구역)을 쓴다.
- 모델: 운영 vLLM(`VLLM_BASE_URL`·`VLLM_MODEL`·`VLLM_API_KEY`, 기본 `qwen35-v3-r16`). 학습 때와 같은 시스템 지시로 구역 글을 보내고
  `{"conditions": [...]}`를 받는다(`tools/sft_eval_model.py`와 같은 형식). 생각 모드는 끈다.
- 출력: `data/reviews/requirements/proposals/9b/predictions_after_validation.jsonl`(공고별 후보 행).
  `requirement_review_queue.py build`가 이 폴더를 읽어 `prefill_candidates`에 `extraction_method=llm`으로 붙인다.
  후보는 검수 전이고 판정에 쓰지 않는다. 검수자가 채택해야 판정에 들어간다.
- 이어 하기: 끝난 공고는 `done.jsonl`에 적고 다시 돌리면 건너뛴다. 원문이 바뀐 공고(지문 다름)는 다시 뽑는다.
- 값(주소·키)은 출력·파일에 남기지 않는다.

사용: python -m tools.extract_queue_proposals_9b [--limit 5] [--workers 2]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "reviews" / "requirements" / "proposals" / "9b"
SYSTEM = ("너는 정부 지원사업 공고의 신청 자격 문장을 조건 JSON으로 바꾸는 추출기다. 문장에 적힌 조건만 뽑고 추측하지 않는다. "
          "출력은 JSON 하나만 낸다: {\"conditions\": [{\"condition_type\": \"ELIGIBILITY|EXCLUSION|...\", \"category\": \"...\", "
          "\"field\": \"...\", \"operator\": \"EQ|GTE|LTE|IN|...|null\", \"value\": ..., \"unit\": \"YEAR|...|null\", "
          "\"raw_text\": \"원문 그대로의 근거 문구\"}]}. raw_text는 입력 문장에 있는 글자를 그대로 옮긴다. "
          "값을 정할 수 없으면 operator·value·unit을 null로 둔다. 조건이 없으면 빈 목록.")  # data/sft/conditions_v1 학습 지시와 같다
MAX_PIECE = 1500  # 운영 vLLM max-model-len 4096 안에 지시·답이 들어가게 구역 글을 자른다
TYPES = {"ELIGIBILITY", "EXCLUSION", "PREFERENCE"}


def pieces(text: str, limit: int = MAX_PIECE) -> list[str]:
    """줄 단위로 limit 글자 안쪽 조각으로 나눈다. 한 줄이 limit보다 길면 그 줄만 잘라 쓴다."""
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) > limit and cur:
            out.append(cur)
            cur = ""
        cur += line
    if cur.strip():
        out.append(cur)
    return [p for p in out if p.strip()]


def piece_spans(text: str, segs: list[dict]) -> list[tuple[str, str, int]]:
    """자격·제외 구역을 조각낸 (구역 종류, 조각, 원문 안 시작 위치). 추출과 위치 복원이 같은 순서를 쓴다."""
    out = []
    for seg in segs:
        if seg["condition_type"] not in ("ELIGIBILITY", "EXCLUSION"):
            continue
        cursor = seg["start"]
        for piece in pieces(text[seg["start"]:seg["end"]]):
            at = text.find(piece, cursor, seg["end"])
            at = cursor if at < 0 else at
            out.append((seg["condition_type"], piece, at))
            cursor = at + len(piece)
    return out


MAX_LIST_VALUES = 60  # 값 목록이 이보다 길면 모델이 같은 패턴을 되풀이한 것으로 보고 버린다(예: 업종 코드를 끝없이 세기)


def _salvage(t: str) -> list[dict] | None:
    """잘리거나 한 항목이 깨진 출력에서 온전한 조건 객체만 건진다. "conditions" 배열 안의 객체를 하나씩 읽는다."""
    m = re.search(r'"conditions"\s*:\s*\[', t)
    if not m:
        return None
    dec, i, out = json.JSONDecoder(), m.end(), []
    while i < len(t):
        j = t.find("{", i)
        if j < 0:
            break
        try:
            obj, end = dec.raw_decode(t, j)
        except json.JSONDecodeError:
            k = t.find("}, {", j)  # 깨진 객체는 건너뛰고 다음 객체부터
            if k < 0:
                break
            i = k + 2
            continue
        if isinstance(obj, dict):
            out.append(obj)
        i = end
    return out or None


def parse_output(text: str) -> list[dict] | None:
    """모델 출력 → 조건 목록. 전체 JSON이 깨졌으면(최대 길이에서 잘림, 따옴표 누락 등) 온전한 조건만 건진다."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    conds = None
    start, end = t.find("{"), t.rfind("}")
    if 0 <= start < end:
        try:
            obj = json.loads(t[start:end + 1])
            conds = obj.get("conditions") if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            conds = None
    if not isinstance(conds, list):
        conds = _salvage(t)
    if conds is None:
        return None
    return [c for c in conds if isinstance(c, dict)
            and not (isinstance(c.get("value"), list) and len(c["value"]) > MAX_LIST_VALUES)]


def to_rows(notice_id: str, piece: str, seg_type: str, conds: list[dict], start: int, offset: int | None = None) -> list[dict]:
    """모델 조건 → load_proposals 행. 근거 문구가 조각 안에 없으면 버린다(지어낸 근거). 종류가 비면 구역 종류를 쓴다.
    offset(조각의 원문 안 시작 위치)을 주면 source.span에 남겨, 같은 문구가 원문에 여러 번 나와도 검수 큐가 이 조각 안에서 위치를 찾게 한다."""
    rows = []
    for c in conds:
        quote = str(c.get("raw_text") or "").strip()
        if not quote or quote not in piece:
            continue
        ctype = c.get("condition_type") if c.get("condition_type") in TYPES else seg_type
        rows.append({"condition_id": f"9B:{notice_id}:{start + len(rows)}", "notice_id": notice_id, "condition_type": ctype,
                     "field": c.get("field") or c.get("category"), "category_id": c.get("category"),
                     "operator": c.get("operator"), "value": c.get("value"), "unit": c.get("unit"), "raw_text": quote,
                     "source": {"evidence_text": quote, **({"span": [offset, offset + len(piece)]} if offset is not None else {})},
                     "extractor": "qwen35-9b-ft", "review_status": "UNREVIEWED"})
    return rows


class Client:
    def __init__(self, base: str, model: str, key: str, timeout: int = 120):
        self.url, self.model, self.key, self.timeout = base.rstrip("/") + "/chat/completions", model, key, timeout

    def complete(self, text: str) -> str:
        body = {"model": self.model, "temperature": 0, "max_tokens": 2048,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(self.url, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}",
                                      "User-Agent": "jiwongak-extract/1.0"})  # RunPod 프록시(Cloudflare)가 기본 urllib 이름을 막는다(1010)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r)["choices"][0]["message"]["content"] or ""


def targets(engine) -> list[tuple[str, str, list[dict]]]:
    """(공고 ID, 원문, 구역) — 모집 중·본문 미검수 공고만, 검수 큐와 같은 원문으로. 마감이 가까운 순."""
    from tools.requirement_review_queue import compose_source
    by: dict[str, list[dict]] = {}
    for c in engine.chunks:
        by.setdefault(c["notice_id"], []).append(c)
    out = []
    for n in engine.notices:
        if n.get("text_requirements", "unparsed") == "reviewed" or not engine.is_listed(n):
            continue
        text, segs = compose_source(by.get(n["notice_id"], []))
        if text:
            out.append((n.get("deadline") or "9999", n["notice_id"], text, segs))
    out.sort(key=lambda t: (str(t[0]), t[1]))  # 마감이 가까운 공고부터
    return [t[1:] for t in out]


def run(client, items, out_dir: Path = OUT_DIR, workers: int = 1, limit: int | None = None) -> dict:
    from tools.requirement_review_queue import source_hash
    out_dir.mkdir(parents=True, exist_ok=True)
    pred_path, done_path = out_dir / "predictions_after_validation.jsonl", out_dir / "done.jsonl"
    done = {}
    if done_path.exists():
        for line in done_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                done[d["notice_id"]] = d.get("source_hash")
    todo = [it for it in items if done.get(it[0]) != source_hash(it[1])]
    if limit:
        todo = todo[:limit]
    stats, lock = Counter(), threading.Lock()
    state = {"fail_streak": 0, "stop": False}

    def one(it):
        nid, text, segs = it
        if state["stop"]:
            return
        rows, errors, run_id = [], 0, uuid.uuid4().hex[:12]
        for seg_type, piece, at in piece_spans(text, segs):
            try:
                conds = parse_output(client.complete(piece))
            except Exception:  # noqa: BLE001 — 한 조각 실패는 세고 넘어간다
                conds, errors = None, errors + 1
            if conds is None:
                with lock:
                    stats["bad_output"] += 1
                continue
            rows += to_rows(nid, piece, seg_type, conds, len(rows), at)
            with lock:
                stats["calls"] += 1
        with lock:
            if errors:  # 호출 실패가 있으면 끝난 것으로 적지 않는다(다음 실행에서 다시). 연속으로 실패하면 멈춘다(Pod 꺼짐 등)
                stats["notices_failed"] += 1
                state["fail_streak"] += 1
                if state["fail_streak"] >= 5:
                    state["stop"] = True
                    stats["stopped_on_failures"] = 1
                return
            state["fail_streak"] = 0
            with pred_path.open("a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps({**r, "run_id": run_id}, ensure_ascii=False) + "\n")
            with done_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"notice_id": nid, "run_id": run_id, "source_hash": source_hash(text), "candidates": len(rows),
                                    "errors": errors, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
            stats["notices"] += 1
            stats["candidates"] += len(rows)
            if stats["notices"] % 25 == 0:
                print(json.dumps({"progress": stats["notices"], "of": len(todo), **stats}, ensure_ascii=False), flush=True)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, todo))
    dedupe(pred_path, done_path)
    return {"targets": len(items), "ran": len(todo), "seconds": round(time.time() - t0), **stats}


def dedupe(pred_path: Path, done_path: Path) -> None:
    """같은 공고를 다시 뽑았으면 마지막 실행(done.jsonl 마지막 기록의 run_id)의 후보만 남긴다."""
    last: dict[str, dict] = {}
    if done_path.exists():
        for line in done_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                last[d["notice_id"]] = d
    done_path.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in last.values()), encoding="utf-8")
    if not pred_path.exists():
        return
    rows = [json.loads(x) for x in pred_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    keep = [r for r in rows if r["notice_id"] in last and r.get("run_id") == last[r["notice_id"]].get("run_id")]
    pred_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep), encoding="utf-8")


def backfill_spans(items, pred_path: Path) -> dict:
    """span 없이 뽑힌 앞선 후보에 조각 위치를 채운다. 후보는 조각 순서대로 쌓였으니 앞에서부터 근거가 든 조각을 짝짓는다."""
    if not pred_path.exists():
        return {"rows": 0, "filled": 0}
    by = {nid: (text, segs) for nid, text, segs in items}
    rows = [json.loads(x) for x in pred_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    filled, cursor = 0, {}
    for r in rows:
        src = r.setdefault("source", {})
        if src.get("span") or r["notice_id"] not in by:
            continue
        spans = piece_spans(*by[r["notice_id"]])
        i = cursor.get(r["notice_id"], 0)
        quote = src.get("evidence_text") or r.get("raw_text") or ""
        hits = [j for j in range(i, len(spans)) if quote and quote in spans[j][1]]
        same = [j for j in hits if spans[j][0] == r.get("condition_type")]  # 구역 종류가 같은 조각을 먼저
        if hits:
            j = (same or hits)[0]
            src["span"] = [spans[j][2], spans[j][2] + len(spans[j][1])]
            cursor[r["notice_id"]] = j
            filled += 1
    tmp = pred_path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    os.replace(tmp, pred_path)
    return {"rows": len(rows), "filled": filled}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=1, help="동시 호출 수. 운영 답변과 Pod를 나눠 쓰므로 기본 1")
    ap.add_argument("--backfill-spans", action="store_true", help="앞서 뽑은 후보에 조각 위치만 채우고 끝낸다(모델 호출 없음)")
    a = ap.parse_args(argv)
    if a.backfill_spans:
        from tools.graphrag.engine import Engine
        print(json.dumps(backfill_spans(targets(Engine(use_cleaned=True)), OUT_DIR / "predictions_after_validation.jsonl"), ensure_ascii=False))
        return 0
    base, key = os.environ.get("VLLM_BASE_URL"), os.environ.get("VLLM_API_KEY", "")
    if not base:
        print("VLLM_BASE_URL 없음", file=sys.stderr)
        return 1
    from tools.graphrag.engine import Engine
    eng = Engine(use_cleaned=True)
    res = run(Client(base, os.environ.get("VLLM_MODEL") or "qwen35-v3-r16", key), targets(eng), workers=a.workers, limit=a.limit)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
