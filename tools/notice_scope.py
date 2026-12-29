#!/usr/bin/env python3
"""공고마다 '어떤 기업만 받는가'를 미리 읽어 둔다. 챗봇이 공고를 고르는 순서에만 쓰고 자격 판정에는 쓰지 않는다.

업종을 적지 않은 이용자에게 '방산 회원사만', '배달앱 가맹점만' 같은 공고가 먼저 나오던 것을 막는다(docs/evaluation/EVAL_챗봇추천순서_20261228.md).
매일·6시간 간격 수집(tools/pipeline/daily.py)이 새 공고와 원문이 바뀐 공고만 gpt-6-luna로 한 번 읽는다. 연락처는 가려 보낸다.
읽은 것이 없는 공고는 tools/graphrag/industries.py의 업종 이름 규칙으로 순서를 정한다.

끄는 법: config/auto_review_policy.json의 notice_scope.enabled=false로 배포하거나, 서버 .env에 NOTICE_SCOPE=off.

  python -m tools.notice_scope              # 있는 결과로 서비스 파일만 다시 쓴다(모델을 부르지 않음)
  python -m tools.notice_scope --read       # 아직 읽지 않은 공고를 읽는다(OpenAI 비용)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import review_draft as rd  # noqa: E402
from tools.auto_table_run import MAX_ERRORS, OFF, mask  # noqa: E402
from tools.graphrag import industries  # noqa: E402
from tools.requirement_review_queue import QUEUE, SERVICE_SPLIT, compose_source, read_jsonl  # noqa: E402

log = logging.getLogger("jiwongak.notice_scope")
FILE = "notice_scopes.jsonl"
DEFAULT = ROOT / "data/reviews/requirements/service" / FILE
LIMITED = ("industry", "special")
MAX_TEXT = 1500  # 지원 대상은 앞부분에 있다
SECONDS = 600  # 남은 공고는 다음 회차에 읽는다. 이미 시작한 호출은 기다리므로 수집 단계 제한(1200초)보다 넉넉히 짧게 둔다

SYSTEM = """정부 지원사업 공고의 제목과 지원 대상 원문을 읽고, 신청 기업이 반드시 속해야 하는 범위를 적는다.
scope:
 - open: 여러 업종이 신청할 수 있다. 지역, 기업 규모, 업력, 대표 나이, 매출, 수출 실적, 공장 보유만 정한 것은 open이다. 소상공인·소기업·창업기업·예비창업자·벤처기업·여성기업·수출기업을 받는 것, 채용이나 폐업 같은 상황을 정한 것도 open이다(다른 표가 따로 본다). 제조업 전체를 받는 것도 open이다. 신청 경로가 여럿이고 그중 하나라도 두루 받으면 open이다.
 - industry: 모든 신청 경로가 특정 업종·품목·기술 분야·사업 활동의 기업만 받는다.
 - special: 모든 신청 경로가 특정 지정·인증·회원·가맹점·입주·조직 유형(사회적기업, 협회 회원사, 이미 선정된 기업, 농업인 등)만 받는다.
 - unknown: 원문이 모자라 알 수 없다.
제목의 업종 표현, 우대·가점, 예시, 지원하는 활동(수출, 디자인, 특허 등)만으로 industry라 하지 않는다. 다만 원문이 짧고 사업 자체가 한 업종을 위한 것이 제목에서 분명하면 industry다.
names: industry·special이면 그 업종·품목·자격을 이르는 짧은 낱말 1~6개(이용자가 자기 회사를 말할 때 쓸 만한 말. 예: 농식품, 식품, 농업). open이면 빈 목록.
quote: 근거 구절을 원문이나 제목에서 그대로 40자 안으로."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["scope", "names", "quote"],
          "properties": {"scope": {"enum": ["open", *LIMITED, "unknown"]}, "names": {"type": "array", "items": {"type": "string"}}, "quote": {"type": "string"}}}


class Reader(rd.Client):
    def body(self, text: str) -> dict:
        return {"model": self.name, "reasoning_effort": self.effort, "max_completion_tokens": 2000,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "notice_scope", "strict": True, "schema": SCHEMA}}}


def enabled(policy: dict | None = None, env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    if env.get("NOTICE_SCOPE", "on").strip().lower() in OFF:
        return False
    if policy is None:
        from tools.auto_review import load_policy
        policy = load_policy()
    return (policy.get("notice_scope") or {}).get("enabled") is True


def key_of(title: str | None, text: str) -> str:
    """제목도 읽으므로 제목이나 원문이 바뀌면 다시 읽는다."""
    return hashlib.sha256(f"{title or ''}\n{text}".encode()).hexdigest()[:16]


def shut_out(scope: dict, question: str, said: set[str]) -> bool:
    """질문과 이용자 업종(said)에 없는 곳만 받는 공고인가."""
    if scope.get("scope") not in LIMITED:
        return False
    names = [n for n in scope.get("names") or [] if len(re.sub(r"\s", "", n)) >= 2]
    asked = re.sub(r"\s", "", question)
    return not (industries.named(" ".join([*names, scope.get("quote") or ""])) & said or any(re.sub(r"\s", "", n) in asked for n in names))


def usable(r: dict) -> bool:
    """순서에 쓸 수 있는 행인가. 모델이 모른다고 한 공고와 형식이 깨진 행은 그 공고만 업종 이름 규칙으로 정한다."""
    names = r.get("names")
    return r.get("scope") in ("open", *LIMITED) and isinstance(names, list) and all(isinstance(n, str) for n in names) and isinstance(r.get("quote"), str)


def load(path: Path) -> tuple[dict, Counter]:
    """({(공고, 열쇠): 결과}, 실패 수)"""
    good, bad = {}, Counter()
    for r in read_jsonl(path):
        k = (r["notice_id"], r["key"])
        if r.get("scope"):
            good[k] = r
        else:
            bad[k] += 1
    return good, bad


def read(rows: list[dict], cache: Path, client, limit: int, workers: int = 12, seconds: float = SECONDS) -> dict:
    """아직 읽지 않은 공고를 앞에서부터 limit건 읽어 cache에 덧붙인다. 한 공고 실패가 전체를 멈추지 않는다."""
    good, bad = load(cache)
    todo = [r for r in rows if (r["notice_id"], r["key"]) not in good and bad[(r["notice_id"], r["key"])] < MAX_ERRORS]
    t0, lock, stats = time.time(), threading.Lock(), Counter()
    cache.parent.mkdir(parents=True, exist_ok=True)

    def one(r: dict) -> None:
        if time.time() - t0 > seconds:
            return
        rec = {"notice_id": r["notice_id"], "key": r["key"]}
        try:
            raw, usage = client.complete(f"제목: {mask(r['title'] or '')}\n지원 대상 원문:\n{mask(r['text'])[:MAX_TEXT]}")
            got = json.loads(raw)
            rec.update(scope=got["scope"], names=got["names"], quote=got["quote"], usage=usage)
        except Exception as ex:  # noqa: BLE001
            rec["error"] = f"{type(ex).__name__}: {str(ex)[:120]}"
        with lock:
            stats["error" if rec.get("error") else "ok"] += 1
            with cache.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo[:limit]))
    return {"left": len(todo) - stats["ok"], **stats, "seconds": round(time.time() - t0)}


def write(rows: list[dict], cache: Path, out: Path) -> dict:
    """지금 원문으로 읽은 결과만 서비스 파일에 적는다(임시 파일에 쓰고 바꿔 끼운다)."""
    good, _ = load(cache)
    lines = [{k: g[k] for k in ("notice_id", "key", "scope", "names", "quote")} for r in rows if (g := good.get((r["notice_id"], r["key"])))]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return {"open": len(rows), "written": len(lines), **Counter(x["scope"] for x in lines)}


def attach(engine, path: Path | None = None) -> int:
    """엔진에 읽어 둔 범위를 붙이고 붙은 공고 수를 돌려준다. 어떤 문제든 업종 이름 규칙으로 계속 서비스한다."""
    engine.scopes = {}
    try:
        path = path or DEFAULT
        if not enabled() or not path.exists():
            return 0
        rows = {r["notice_id"]: r for r in read_jsonl(path) if r["notice_id"] in engine.by_id}
        chunks: dict[str, list[dict]] = {}
        for c in engine.chunks:
            if c["notice_id"] in rows:
                chunks.setdefault(c["notice_id"], []).append(c)
        engine.scopes = {nid: r for nid, r in rows.items()
                         if usable(r) and key_of(engine.by_id[nid].get("title"), compose_source(chunks.get(nid, []))[0]) == r["key"]}
        log.info("notice scopes: %d of %d", len(engine.scopes), len(rows))
    except Exception as e:  # noqa: BLE001
        log.error("notice scopes off: %s", type(e).__name__)
    return len(engine.scopes)


def main(argv: list[str] | None = None) -> int:
    from tools.auto_review import load_policy
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--queue", type=Path, default=QUEUE)
    ap.add_argument("--read", action="store_true", help="아직 읽지 않은 공고를 읽는다(OpenAI 비용)")
    ap.add_argument("--limit", type=int, help="한 번에 읽을 공고 수(기본: 정책의 max_notices_per_run)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    policy = load_policy()
    if not enabled(policy):
        print(json.dumps({"enabled": False}))
        return 0
    rows = [{"notice_id": r["notice_id"], "title": r.get("title"), "text": r["source_text"], "key": key_of(r.get("title"), r["source_text"])}
            for r in read_jsonl(a.queue) if r.get("is_open") and r.get("source_text") and not r.get("stale_source")]
    cache, made = a.queue.parent / "notice_scope" / "read.jsonl", None
    if a.read:
        e = rd.env()
        limit = a.limit if a.limit is not None else int(policy["notice_scope"].get("max_notices_per_run", 2000))
        try:
            made = read(rows, cache, Reader("luna", {"OPENAI_API_KEY": e.get("OPENAI_API_KEY") or e.get("OPEN_API")}, effort="low", timeout=90), limit)
        except (Exception, SystemExit) as ex:  # noqa: BLE001 — 모델에 닿지 못해도 있는 결과로 순서를 정한다
            made = {"error": type(ex).__name__}
    print(json.dumps({"enabled": True, "read": made, **write(rows, cache, a.queue.parent / SERVICE_SPLIT / FILE)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
