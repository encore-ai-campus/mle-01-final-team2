#!/usr/bin/env python3
"""검수 초안: 사람 검수(RED) 공고를 LLM이 먼저 검수한 초안을 만들고, 사람 검수와 견준다(2026-12-22 팀장 결정).

사람 셋이 1,000개 넘는 공고를 다 볼 수 없어서, 모델이 조건·조건 사이 논리(AND/OR)·공고 전체 확인 여부까지 초안을 쓰고
사람은 표본만 검수해 정확도를 잰다. 같은 과제를 두 모델로 돌려 비교한다(포트폴리오 기록).
- luna: OpenAI gpt-6-luna. 공고 원문 전체를 한 번에 보낸다(긴 문맥)
- 9b  : 운영 RunPod vLLM의 파인튜닝 9B(qwen35-v3-r16). 서버 최대 길이가 4,096토큰이라 원문을 1,500자 조각으로 나눠 보내고,
        조각마다 받은 논리를 AND로 잇는다(조각을 넘는 '또는'은 못 본다 — 비교 때 이 한계를 함께 적는다)
두 모델 모두 같은 시스템 지시·같은 출력 형식(JSON 스키마)을 쓴다.

초안은 **판정에 쓰지 않는다**. 로컬 파일(data/reviews/requirements/drafts/, git 제외)에만 쓰고 Supabase·엔진에 넣지 않는다.
조건 상태는 DRAFT로 둔다(엔진·ingest는 VERIFIED만 읽는다).

사용:
  python -m tools.review_draft export                      # Supabase에서 모집 중·미검수·RED 공고를 targets.jsonl로(읽기만)
  python -m tools.review_draft sample --n 50 --seed 20261222  # 사람 검수 표본(길이·출처 층화) sample.json
  python -m tools.review_draft run --model luna --ids pilot   # pilot(표본 앞 10개)·sample·all
  python -m tools.review_draft run --model 9b --ids all --workers 2
  python -m tools.review_draft cost                         # 실행 기록의 토큰·시간·비용 요약
  python -m tools.review_draft score                        # 표본 중 사람이 검수 완료한 공고와 비교
값(키·주소)은 출력·파일에 남기지 않는다.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.requirement_review_queue import make_id  # noqa: E402

DRAFT_DIR = Path(os.environ.get("REVIEW_DRAFT_DIR") or ROOT / "data" / "reviews" / "requirements" / "drafts")  # 워크트리에서 돌릴 때 본 체크아웃 폴더를 줄 수 있다
FIELDS = ["BUSINESS_TYPE", "BUSINESS_LOCATION", "APPLICANT_ADDRESS", "BUSINESS_AGE", "APPLICANT_AGE", "REPRESENTATIVE_AGE",
          "APPLICANT_TYPE", "INDUSTRY", "EMPLOYEE_COUNT", "REVENUE", "FINANCIAL_STATUS", "BUSINESS_REGISTRATION",
          "FOR_PROFIT_STATUS", "CERTIFICATION", "INTELLECTUAL_PROPERTY", "PARTICIPATION_HISTORY", "HIRE_STATUS",
          "DOCUMENT_SUBMISSION", "QUALITATIVE_QUALIFICATION", "OTHER"]  # configs/condition_field_map_v1.json + 검수 정답에 쓰는 두 개
OPERATORS = ["EQ", "NEQ", "GT", "GTE", "LT", "LTE", "IN", "NOT_IN", "BETWEEN", "EXISTS", "NOT_EXISTS"]
UNITS = ["YEAR", "MONTH", "DAY", "PERSON", "COUNT", "PERCENT", "KRW"]
KINDS = ["ELIGIBILITY", "EXCLUSION", "PREFERENCE"]
MAX_PIECE = 900  # 운영 vLLM max-model-len 4096 안에 지시(약 600토큰)·조각(약 900토큰)·답(최대 2,400토큰)이 들어가게(시범: 1,500자면 답이 1,800토큰에서 잘림)
MAX_TOKENS_9B = 2400

# 가격(1M 토큰당 USD, OpenAI 공식 가격표 2026-12-22 확인, Standard·입력 272K 이하)
PRICE = {"luna": {"input": 0.10, "cached": 0.01, "output": 0.50}}

SYSTEM = (
    "너는 정부 지원사업 공고의 신청 자격을 검수하는 검수자다. 입력은 공고의 자격·제외 구역 원문이다. "
    "원문에 적힌 것만 근거로 아래 JSON 하나를 낸다. 추측하지 않는다.\n"
    "1) conditions: 신청 자격(ELIGIBILITY), 신청 제외(EXCLUSION), 우대·가점(PREFERENCE) 조건. 조건마다 짧은 id(c1, c2 …), "
    "field(정해진 목록), operator·value·unit(정할 수 없으면 null), raw_text(원문 글자 그대로의 근거 문구, 띄어쓰기까지 같게), "
    "strength(꼭 지켜야 하면 hard, '권장·가능·예정'처럼 약하면 soft).\n"
    "2) groups: ELIGIBILITY 조건 사이의 논리. 각 묶음은 id(g1 …), op(AND 또는 OR), members(조건 id나 다른 묶음 id). "
    "'또는·중 하나·이거나'는 OR, 나열·'및'·'모두'는 AND. root에 맨 위 묶음 id를 쓴다. ELIGIBILITY 조건이 하나면 groups는 비우고 root에 그 조건 id. "
    "EXCLUSION은 하나라도 해당하면 신청 불가이므로 groups에 넣지 않는다. PREFERENCE도 넣지 않는다.\n"
    "3) complete: 원문의 신청 자격·제외 조건을 빠짐없이 다 적었으면 true. 원문이 잘려 있거나 '별도 공고 참조'처럼 다른 문서를 봐야 하면 false.\n"
    "4) ambiguous: 해석이 갈려 사람이 봐야 할 점을 짧게(없으면 빈 목록). 5) confidence: high·medium·low.\n"
    "예: '서울 소재 중소기업 또는 예비창업자' → c1 BUSINESS_LOCATION IN [\"서울\"], c2 BUSINESS_TYPE IN [\"중소기업\"], "
    "c3 APPLICANT_TYPE IN [\"예비창업자\"], groups [g1 AND [c1,c2], g2 OR [g1,c3]], root g2."
)


def output_schema() -> dict:
    """두 모델 공통 출력 스키마(OpenAI strict 구조화 출력에 맞게 재귀 없이 묶음 목록으로 둔다)."""
    scalar = [{"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "null"}]
    value = {"anyOf": [*scalar, {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "number"}]}},
                       {"type": "object", "properties": {"lower": {"type": ["number", "null"]}, "upper": {"type": ["number", "null"]}},
                        "required": ["lower", "upper"], "additionalProperties": False}]}
    cond = {"type": "object", "additionalProperties": False,
            "properties": {"id": {"type": "string"}, "condition_type": {"enum": KINDS}, "field": {"enum": FIELDS},
                           "operator": {"enum": [*OPERATORS, None]}, "value": value, "unit": {"enum": [*UNITS, None]},
                           "raw_text": {"type": "string"}, "strength": {"enum": ["hard", "soft"]}},
            "required": ["id", "condition_type", "field", "operator", "value", "unit", "raw_text", "strength"]}
    group = {"type": "object", "additionalProperties": False,
             "properties": {"id": {"type": "string"}, "op": {"enum": ["AND", "OR"]}, "members": {"type": "array", "items": {"type": "string"}}},
             "required": ["id", "op", "members"]}
    return {"type": "object", "additionalProperties": False,
            "properties": {"conditions": {"type": "array", "items": cond}, "groups": {"type": "array", "items": group},
                           "root": {"type": ["string", "null"]}, "complete": {"type": "boolean"},
                           "ambiguous": {"type": "array", "items": {"type": "string"}}, "confidence": {"enum": ["high", "medium", "low"]}},
            "required": ["conditions", "groups", "root", "complete", "ambiguous", "confidence"]}


# ---------- 입출력 ----------
def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def env() -> dict:
    from dotenv import dotenv_values
    return {**dotenv_values(os.environ.get("REVIEW_DRAFT_ENV") or ROOT / ".env"), **os.environ}


def export(out: Path = DRAFT_DIR / "targets.jsonl", tiers: tuple[str, ...] = ("RED",)) -> dict:
    """모집 중·미검수 공고 중 tiers 단계를 내려받는다(Supabase 읽기만)."""
    from api.repositories.supabase_rest import SupabaseRest
    db = SupabaseRest.from_env(env())
    if db is None:
        raise SystemExit("SUPABASE_URL·SUPABASE_SECRET_KEY가 없다")
    rows = db.select("review_queue", "notice_id,req_id,source_system,source_text,source_hash,notice_meta,payload->auto_review",
                     {"review_status": "eq.UNREVIEWED"}, order="notice_id.asc")  # 정렬이 없으면 1,000행씩 나눠 읽을 때 행이 빠진다
    keep = []
    for r in rows:
        meta, ar = r.get("notice_meta") or {}, r.get("auto_review") or {}
        if not meta.get("is_open") or ar.get("tier") not in tiers:
            continue
        keep.append({"notice_id": r["notice_id"], "req_id": r.get("req_id"), "source_system": r.get("source_system"),
                     "title": meta.get("title"), "deadline": meta.get("deadline"), "tier": ar.get("tier"),
                     "source_text": r.get("source_text") or "", "source_hash": r.get("source_hash")})
    keep.sort(key=lambda x: x["notice_id"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in keep), encoding="utf-8")
    return {"targets": len(keep), "chars": sum(len(x["source_text"]) for x in keep), "by_source": dict(Counter(x["source_system"] for x in keep))}


def sample(targets: list[dict], n: int = 50, seed: int = 20261222) -> list[str]:
    """출처 × 길이(세 구간) 층화 표본. 사람 검수 몫이 너무 길어지지 않게 2만 자 넘는 공고는 뺀다(전체 실행에는 들어간다)."""
    pool = [t for t in targets if 0 < len(t["source_text"]) <= 20000]
    lens = sorted(len(t["source_text"]) for t in pool)
    cut = (lens[len(lens) // 3], lens[2 * len(lens) // 3])
    strata: dict[tuple, list] = {}
    for t in pool:
        b = 0 if len(t["source_text"]) <= cut[0] else 1 if len(t["source_text"]) <= cut[1] else 2
        strata.setdefault((t["source_system"], b), []).append(t["notice_id"])
    rng = random.Random(seed)
    picked: list[str] = []
    keys = sorted(strata)
    total = sum(len(v) for v in strata.values())
    for k in keys:  # 비례 배분(최소 1)
        m = max(1, round(n * len(strata[k]) / total))
        picked += rng.sample(sorted(strata[k]), min(m, len(strata[k])))
    rng.shuffle(picked)
    return picked[:n]


# ---------- 모델 호출 ----------
def pieces(text: str, limit: int = MAX_PIECE) -> list[tuple[str, int]]:
    """줄 단위로 limit 글자 안쪽 조각과 원문 안 시작 위치."""
    out, cur, cur_start, pos = [], "", 0, 0
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if cur:
                out.append((cur, cur_start))
                cur = ""
            out.append((line[:limit], pos))
            line, pos = line[limit:], pos + limit
        if len(cur) + len(line) > limit and cur:
            out.append((cur, cur_start))
            cur = ""
        if not cur:
            cur_start = pos
        cur += line
        pos += len(line)
    if cur.strip():
        out.append((cur, cur_start))
    return [(p, s) for p, s in out if p.strip()]


class Client:
    """OpenAI 호환 채팅 API. luna는 추론 옵션, 9b는 생각 모드를 끈다. usage를 그대로 돌려준다."""

    def __init__(self, model: str, e: dict, effort: str = "medium", timeout: int = 300):
        self.kind = model
        if model == "luna":
            self.url = "https://api.openai.com/v1/chat/completions"
            self.key, self.name = e.get("OPENAI_API_KEY") or "", "gpt-6-luna"
        else:
            self.url = (e.get("VLLM_BASE_URL") or "").rstrip("/") + "/chat/completions"
            self.key, self.name = e.get("VLLM_API_KEY") or "", e.get("VLLM_MODEL") or "qwen35-v3-r16"
        if not self.key or not self.url.startswith("http"):
            raise SystemExit(f"{model} 접속 정보가 없다")
        self.effort, self.timeout = effort, timeout

    def body(self, text: str) -> dict:
        fmt = {"type": "json_schema", "json_schema": {"name": "review_draft", "strict": True, "schema": output_schema()}}
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}]
        if self.kind == "luna":
            return {"model": self.name, "messages": msgs, "response_format": fmt, "reasoning_effort": self.effort,
                    "max_completion_tokens": 32000}
        return {"model": self.name, "messages": msgs, "response_format": fmt, "temperature": 0, "max_tokens": MAX_TOKENS_9B,
                "chat_template_kwargs": {"enable_thinking": False}}

    def complete(self, text: str) -> tuple[str, dict]:
        req = urllib.request.Request(self.url, json.dumps(self.body(text), ensure_ascii=False).encode("utf-8"),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}",
                                      "User-Agent": "jiwongak-review-draft/1.0"})  # RunPod 프록시가 기본 urllib 이름을 막는다
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    d = json.load(r)
                return d["choices"][0]["message"].get("content") or "", d.get("usage") or {}
            except urllib.error.HTTPError as ex:
                if ex.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"HTTP {ex.code}") from None
            except (OSError, http.client.HTTPException):  # URLError·끊김(RemoteDisconnected)·시간 초과
                if attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError("connection") from None
        raise RuntimeError("retries")


def salvage(text: str) -> dict | None:
    """출력 한도에서 잘린 답: 완성된 조건 객체까지만 살린다. 논리·완결 여부는 버린다(complete=false, 신뢰도 low)."""
    i = text.find('"conditions"')
    if i < 0:
        return None
    body = text[text.find("[", i) + 1:]
    conds, depth, start = [], 0, None
    for k, ch in enumerate(body):
        if ch == "{":
            depth += 1
            start = k if depth == 1 else start
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    conds.append(json.loads(body[start:k + 1]))
                except ValueError:
                    pass
        elif ch == "]" and depth == 0:
            break
    if not conds:
        return None
    return {"conditions": conds, "groups": [], "root": None, "complete": False, "ambiguous": ["출력이 잘려 논리를 못 받음"],
            "confidence": "low", "truncated": True}


def parse(text: str) -> dict | None:
    try:
        d = json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return salvage(text)
        try:
            d = json.loads(m.group(0))
        except ValueError:
            return salvage(text)
    return d if isinstance(d, dict) and isinstance(d.get("conditions"), list) else None


def merge_pieces(parts: list[dict]) -> dict:
    """9b 조각 답을 합친다: 조건 id에 조각 번호를 붙이고, 조각별 root를 AND로 잇는다."""
    conds, groups, roots, amb, conf, complete = [], [], [], [], [], True
    for i, p in enumerate(parts):
        pre = f"p{i + 1}_"
        for c in p.get("conditions", []):
            conds.append({**c, "id": pre + str(c.get("id"))})
        for g in p.get("groups", []):
            groups.append({"id": pre + str(g.get("id")), "op": g.get("op"), "members": [pre + str(m) for m in g.get("members", [])]})
        if p.get("root"):
            roots.append(pre + str(p["root"]))
        amb += p.get("ambiguous", [])
        conf.append(p.get("confidence"))
        complete = complete and bool(p.get("complete"))
    root = roots[0] if len(roots) == 1 else None
    if len(roots) > 1:
        groups.append({"id": "pieces_and", "op": "AND", "members": roots})
        root = "pieces_and"
    order = {"low": 0, "medium": 1, "high": 2}
    return {"conditions": conds, "groups": groups, "root": root, "complete": complete, "ambiguous": amb,
            "confidence": min((c for c in conf if c in order), key=order.get, default="low")}


# ---------- 초안 행 ----------
def anchor(text: str, quote: str, hint: int = 0) -> tuple[int, int] | None:
    """raw_text의 원문 위치. 그대로 없으면 공백을 무시하고 찾는다."""
    if not quote:
        return None
    i = text.find(quote, hint)
    if i < 0:
        i = text.find(quote)
    if i >= 0:
        return i, i + len(quote)
    pat = r"\s*".join(re.escape(ch) for ch in quote if not ch.isspace())
    m = re.search(pat, text) if pat else None
    return (m.start(), m.end()) if m else None


def to_draft_row(t: dict, d: dict) -> dict:
    """모델 답을 검수 행 모양(gold_conditions·gold_logic_roots)으로. 상태는 DRAFT, 판정에 쓰지 않는다."""
    text, nid = t["source_text"], t["notice_id"]
    idmap, conds, unanchored = {}, [], 0
    for c in d.get("conditions", []):
        span = anchor(text, c.get("raw_text") or "")
        if span is None:
            unanchored += 1
            continue
        s, e = span
        kind = c.get("condition_type")
        gid = make_id(nid, kind, s, e, text[s:e])
        idmap[str(c.get("id"))] = gid
        conds.append({"gold_condition_id": gid, "condition_type": kind, "field": c.get("field"), "category": c.get("field"),
                      "operator": c.get("operator"), "value": c.get("value"), "unit": c.get("unit"), "raw_text": text[s:e],
                      "strength": c.get("strength"), "evidence_reference": {"start_char": s, "end_char": e},
                      "review_status": "DRAFT"})
    groups = {str(g.get("id")): g for g in d.get("groups", [])}

    def node(ref: str, seen: frozenset = frozenset()) -> dict | None:
        if ref in idmap:
            return {"node_type": "CONDITION_REF", "condition_id": idmap[ref]}
        g = groups.get(ref)
        if g is None or ref in seen:
            return None
        kids = [k for k in (node(str(m), seen | {ref}) for m in g.get("members", [])) if k]
        if not kids:
            return None
        if len(kids) == 1:
            return kids[0]
        return {"node_type": "LOGICAL_GROUP", "operator": g.get("op"), "children": kids, "review_status": "DRAFT"}

    root = node(str(d["root"])) if d.get("root") else None
    return {"notice_id": nid, "source_hash": t.get("source_hash"), "gold_conditions": conds,
            "gold_logic_roots": [root] if root else [], "whole_notice_conditions_complete": bool(d.get("complete")) and unanchored == 0,
            "draft_meta": {"unanchored": unanchored, "ambiguous": d.get("ambiguous", []), "confidence": d.get("confidence")}}


def run(model: str, targets: list[dict], out_dir: Path = DRAFT_DIR, workers: int = 4, effort: str = "medium") -> dict:
    client = Client(model, env(), effort=effort)
    out = out_dir / f"drafts_{model}.jsonl"
    done = {(r["notice_id"], r["row"].get("source_hash")) for r in read_jsonl(out) if not r.get("error")}
    todo = [t for t in targets if (t["notice_id"], t.get("source_hash")) not in done]  # 원문이 바뀐 공고는 다시 쓴다
    lock, stats = threading.Lock(), Counter()

    def one(t):
        t0 = time.time()
        usage = Counter()
        try:
            chunks = [(t["source_text"], 0)] if model == "luna" else pieces(t["source_text"])
            parts = []
            for text, _start in chunks:
                raw, u = client.complete(text)
                usage["calls"] += 1
                usage["prompt"] += u.get("prompt_tokens", 0)
                usage["completion"] += u.get("completion_tokens", 0)
                usage["reasoning"] += (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0
                usage["cached"] += (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
                p = parse(raw)
                if p and p.get("truncated"):
                    usage["truncated"] += 1
                if p is None:
                    usage["parse_fail"] += 1
                    continue
                parts.append(p)
            if not parts:
                raise RuntimeError("parse")
            d = parts[0] if model == "luna" else merge_pieces(parts)
            rec = {"notice_id": t["notice_id"], "model": client.name, "draft": d, "row": to_draft_row(t, d)}
        except Exception as ex:  # noqa: BLE001 — 한 공고 실패가 전체 실행을 멈추지 않게 기록만 남긴다
            rec = {"notice_id": t["notice_id"], "model": client.name, "error": f"{type(ex).__name__}: {str(ex)[:120]}"}
        rec["usage"], rec["seconds"] = dict(usage), round(time.time() - t0, 2)
        with lock:
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            stats["error" if rec.get("error") else "ok"] += 1
            n = stats["ok"] + stats["error"]
            if n % 20 == 0:
                print(f"{model} {n}/{len(todo)} {time.strftime('%H:%M:%S')}", flush=True)

    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo))
    return {"model": model, "todo": len(todo), **stats, "wall_seconds": round(time.time() - t0, 1)}


def latest(model: str, out_dir: Path = DRAFT_DIR) -> dict[str, dict]:
    """공고별 마지막 성공 기록(이어 하기로 오류 뒤 성공이 있으면 성공을 쓴다)."""
    best: dict[str, dict] = {}
    for r in read_jsonl(out_dir / f"drafts_{model}.jsonl"):
        if not r.get("error") or r["notice_id"] not in best:
            best[r["notice_id"]] = r
    return best


def cost(model: str, ids: set[str] | None = None, out_dir: Path = DRAFT_DIR) -> dict:
    recs = [r for r in read_jsonl(out_dir / f"drafts_{model}.jsonl") if ids is None or r["notice_id"] in ids]
    u = Counter()
    for r in recs:
        u.update(r.get("usage") or {})
    out = {"model": model, "records": len(recs), "errors": sum(1 for r in recs if r.get("error")), **dict(u),
           "seconds_sum": round(sum(r.get("seconds", 0) for r in recs), 1)}
    p = PRICE.get(model)
    if p:
        fresh = u["prompt"] - u["cached"]
        out["usd"] = round((fresh * p["input"] + u["cached"] * p["cached"] + u["completion"] * p["output"]) / 1e6, 4)
    return out


# ---------- 사람 검수와 비교 ----------
FIELD_GROUP = {"BUSINESS_LOCATION": "LOCATION", "APPLICANT_ADDRESS": "ADDRESS", "BUSINESS_AGE": "BUSINESS_AGE",
               "REPRESENTATIVE_AGE": "AGE", "APPLICANT_AGE": "AGE", "BUSINESS_TYPE": "TYPE", "APPLICANT_TYPE": "TYPE"}


def _norm_val(v):
    if isinstance(v, list):
        return tuple(sorted(str(x).replace(" ", "") for x in v))
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, str):
        return v.replace(" ", "")
    return json.dumps(v, sort_keys=True, ensure_ascii=False) if isinstance(v, dict) else v


SIDO = {"서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천", "광주광역시": "광주", "대전광역시": "대전",
        "울산광역시": "울산", "세종특별자치시": "세종", "경기도": "경기", "강원특별자치도": "강원", "강원도": "강원", "충청북도": "충북",
        "충청남도": "충남", "전북특별자치도": "전북", "전라북도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
        "제주특별자치도": "제주", "제주도": "제주", "서울시": "서울", "부산시": "부산", "대구시": "대구", "인천시": "인천", "대전시": "대전",
        "울산시": "울산", "세종시": "세종"}


def _meaning(c: dict):
    """표기만 다른 같은 뜻을 하나로: EQ 'x' = IN ['x'], NEQ 'x' = NOT_IN ['x'], 시도 이름(부산광역시 = 부산시 = 부산)."""
    op, v = c.get("operator"), c.get("value")
    if op in ("EQ", "IN", "NEQ", "NOT_IN") and v is not None and not isinstance(v, dict):
        vals = v if isinstance(v, list) else [v]
        return ("IN" if op in ("EQ", "IN") else "NOT_IN",
                tuple(sorted({SIDO.get(s, s) for s in (str(x).replace(" ", "") for x in vals)})))
    return op, _norm_val(v)


def _overlap(a: dict, b: dict) -> bool:
    ra, rb = a.get("evidence_reference") or {}, b.get("evidence_reference") or {}
    try:
        return ra["start_char"] < rb["end_char"] and rb["start_char"] < ra["end_char"]
    except (KeyError, TypeError):
        return False


def match(pred: dict, gold: dict, strict: bool | str) -> bool:
    """같은 근거 위치(겹침) + 같은 종류·속성 묶음. strict면 연산자·값까지, "meaning"이면 표기 차이를 뺀 연산자·값까지 같아야 한다."""
    if pred.get("condition_type") != gold.get("condition_type") or not _overlap(pred, gold):
        return False
    fp, fg = pred.get("field"), gold.get("field")
    if FIELD_GROUP.get(fp, fp) != FIELD_GROUP.get(fg, fg):
        return False
    if strict == "meaning":
        return _meaning(pred) == _meaning(gold)
    return not strict or (pred.get("operator") == gold.get("operator") and _norm_val(pred.get("value")) == _norm_val(gold.get("value")))


def logic_sig(root: dict | None, conds: dict[str, dict], gold_conds: list[dict], use_gold: bool) -> str | None:
    """논리 트리를 '조건이 가리키는 정답 조건' 기준으로 정규화한 문자열(순서 무시, 한 자식 묶음은 펼친다)."""
    if root is None:
        return None
    if root.get("node_type") == "CONDITION_REF":
        c = conds.get(root.get("condition_id"))
        if c is None:
            return "?"
        if use_gold:
            return c["gold_condition_id"]
        hit = next((g["gold_condition_id"] for g in gold_conds if match(c, g, strict=False)), None)
        return hit or "x"
    kids = sorted(s for s in (logic_sig(k, conds, gold_conds, use_gold) for k in root.get("children", [])) if s)
    flat = []
    for k in kids:  # 같은 연산자 중첩 펼치기
        flat += k[len(root["operator"]) + 1:-1].split("|") if k.startswith(root["operator"] + "(") else [k]
    return f"{root['operator']}({'|'.join(sorted(flat))})" if len(flat) > 1 else (flat[0] if flat else None)


def score_one(pred_row: dict, gold_row: dict) -> dict:
    gold = [c for c in gold_row.get("gold_conditions", []) + gold_row.get("missed_condition_candidates", [])
            if c.get("review_status") == "VERIFIED" and c.get("condition_type") in ("ELIGIBILITY", "EXCLUSION")]
    pred = [c for c in pred_row.get("gold_conditions", []) if c.get("condition_type") in ("ELIGIBILITY", "EXCLUSION")]
    out = {"gold": len(gold), "pred": len(pred)}
    for k, strict in (("loose", False), ("strict", True), ("meaning", "meaning")):
        out[f"tp_{k}"] = sum(1 for p in pred if any(match(p, g, strict) for g in gold))
        out[f"found_{k}"] = sum(1 for g in gold if any(match(p, g, strict) for p in pred))
    # 속성 이름은 달라도 같은 문장을 같은 종류(자격·제외)로 찾았는가
    out["tp_evidence"] = sum(1 for p in pred if any(p["condition_type"] == g["condition_type"] and _overlap(p, g) for g in gold))
    out["found_evidence"] = sum(1 for g in gold if any(p["condition_type"] == g["condition_type"] and _overlap(p, g) for p in pred))
    gmap = {c["gold_condition_id"]: c for c in gold}
    pmap = {c["gold_condition_id"]: c for c in pred_row.get("gold_conditions", [])}
    g_sig = logic_sig((gold_row.get("gold_logic_roots") or [None])[0], gmap, gold, True)
    p_sig = logic_sig((pred_row.get("gold_logic_roots") or [None])[0], pmap, gold, False)
    out["logic_match"] = g_sig is not None and g_sig == p_sig
    out["complete_gold"], out["complete_pred"] = bool(gold_row.get("whole_notice_conditions_complete")), bool(pred_row.get("whole_notice_conditions_complete"))
    return out


def score(models: list[str], gold_rows: list[dict], out_dir: Path = DRAFT_DIR) -> dict:
    res = {}
    for m in models:
        drafts = latest(m, out_dir)
        per = []
        for g in gold_rows:
            d = drafts.get(g["notice_id"])
            if not d or d.get("error"):
                per.append({"notice_id": g["notice_id"], "missing": True})
                continue
            per.append({"notice_id": g["notice_id"], **score_one(d["row"], g)})
        ok = [p for p in per if not p.get("missing")]
        s = Counter()
        for p in ok:
            for k in ("gold", "pred", *(f"{a}_{b}" for a in ("tp", "found") for b in ("evidence", "loose", "meaning", "strict"))):
                s[k] += p[k]
            s["logic_match"] += p["logic_match"]
            s["complete_agree"] += p["complete_gold"] == p["complete_pred"]
            s["complete_pred"] += p["complete_pred"]
            s["complete_pred_true_gold_false"] += p["complete_pred"] and not p["complete_gold"]
        res[m] = {"notices": len(ok), "missing": len(per) - len(ok),
                  **{f"precision_{k}": round(s[f"tp_{k}"] / s["pred"], 4) if s["pred"] else None for k in ("evidence", "meaning")},
                  **{f"recall_{k}": round(s[f"found_{k}"] / s["gold"], 4) if s["gold"] else None for k in ("evidence", "meaning")},
                  "precision_loose": round(s["tp_loose"] / s["pred"], 4) if s["pred"] else None,
                  "recall_loose": round(s["found_loose"] / s["gold"], 4) if s["gold"] else None,
                  "precision_strict": round(s["tp_strict"] / s["pred"], 4) if s["pred"] else None,
                  "recall_strict": round(s["found_strict"] / s["gold"], 4) if s["gold"] else None,
                  "logic_match_rate": round(s["logic_match"] / len(ok), 4) if ok else None,
                  "complete_agree_rate": round(s["complete_agree"] / len(ok), 4) if ok else None,
                  "complete_claimed": s["complete_pred"], "complete_overclaim": s["complete_pred_true_gold_false"], "per_notice": per}
    return res


def fetch_verified(ids: list[str]) -> list[dict]:
    from api.repositories.supabase_rest import SupabaseRest
    db = SupabaseRest.from_env(env())
    rows = db.select("review_queue", "notice_id,review_status,gold_conditions,missed_condition_candidates,gold_logic_roots,"
                     "whole_notice_conditions_complete", {"review_status": "eq.VERIFIED"}, order="notice_id.asc")
    want = set(ids)
    return [r for r in rows if r["notice_id"] in want]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export")
    s = sub.add_parser("sample")
    s.add_argument("--n", type=int, default=50)
    s.add_argument("--seed", type=int, default=20261222)
    r = sub.add_parser("run")
    r.add_argument("--model", choices=["luna", "9b"], required=True)
    r.add_argument("--ids", choices=["pilot", "sample", "all"], default="pilot")
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--effort", default="medium")
    c = sub.add_parser("cost")
    c.add_argument("--ids", choices=["pilot", "sample", "all"], default="all")
    sub.add_parser("score")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    targets = read_jsonl(DRAFT_DIR / "targets.jsonl")
    sample_file = DRAFT_DIR / "sample.json"

    def pick(which: str) -> list[dict]:
        if which == "all":
            return targets
        ids = json.loads(sample_file.read_text(encoding="utf-8"))["ids"]
        ids = ids[:10] if which == "pilot" else ids
        by = {t["notice_id"]: t for t in targets}
        return [by[i] for i in ids if i in by]

    if a.cmd == "export":
        print(json.dumps(export(), ensure_ascii=False))
    elif a.cmd == "sample":
        ids = sample(targets, a.n, a.seed)
        by = {t["notice_id"]: t for t in targets}
        sample_file.write_text(json.dumps({"seed": a.seed, "n": len(ids), "ids": ids,
                                           "pilot": ids[:10], "titles": {i: by[i]["title"] for i in ids}}, ensure_ascii=False, indent=1),
                               encoding="utf-8")
        print(json.dumps({"n": len(ids), "chars": sum(len(by[i]["source_text"]) for i in ids),
                          "by_source": dict(Counter(by[i]["source_system"] for i in ids))}, ensure_ascii=False))
    elif a.cmd == "run":
        print(json.dumps(run(a.model, pick(a.ids), workers=a.workers, effort=a.effort), ensure_ascii=False))
    elif a.cmd == "cost":
        ids = None if a.ids == "all" else {t["notice_id"] for t in pick(a.ids)}
        for m in ("luna", "9b"):
            print(json.dumps(cost(m, ids), ensure_ascii=False))
    elif a.cmd == "score":
        ids = json.loads(sample_file.read_text(encoding="utf-8"))["ids"]
        gold = fetch_verified(ids)
        res = score(["luna", "9b"], gold)
        print(json.dumps({"verified_in_sample": len(gold), **{m: {k: v for k, v in x.items() if k != "per_notice"} for m, x in res.items()}},
                         ensure_ascii=False, indent=1))
        (DRAFT_DIR / "score.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
