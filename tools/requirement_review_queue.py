"""REQ_UNPARSED 공고의 본문 요건 검수 큐(결정 B-3 ②: 모델·규칙 추출 후 사람 검수). 설계: docs/architecture/DESIGN_요건검수큐_v0.1.md

  build   서비스 공고 중 본문 요건이 검수되지 않은 공고(text_requirements≠reviewed)를 큐 행으로 만든다.
          원문은 자격·제외 구역(공고 요약 신청 자격, 첨부 신청 자격·제외 대상)을 이어 붙인 글이고,
          규칙 추출 후보(tools/graphrag/extract_req)와 선택적으로 모델 추출 후보(--proposals)를 '사전 채움'으로 싣는다.
          사전 채움은 검수 전 후보다. 판정에 쓰지 않는다(decision_possible=false).
  ingest  사람이 VERIFIED로 바꾼 행만 검사해 gold_bridge가 읽는 모양(reviewed_condition_gold.jsonl·reviewed_logic_gold.jsonl)으로 쓴다.
          검사에 걸린 행은 건너뛰고 사유를 보고서에 남긴다(fail-closed, 행 단위).
  status  큐 상태 집계.

- 큐와 검수 결과는 골든셋(data/goldsets)과 섞지 않는다. 서비스 검수 결과는 평가 정답으로 쓰지 않는다.
- 첨부에서 추출한 원문을 담으므로 data/reviews/는 git에 올리지 않는다(로컬 전용).
- 다시 build해도 사람이 손댄 행(UNREVIEWED가 아니거나 조건이 있는 행)은 덮어쓰지 않는다. 원문이 바뀌었으면 stale_source로 표시하고 ingest가 건너뛴다.

사용:
  python tools/requirement_review_queue.py build [--open-only] [--limit N] [--proposals 파일·폴더]
  python tools/requirement_review_queue.py ingest
  python tools/requirement_review_queue.py status
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


QUEUE_DIR = ROOT / "data" / "reviews" / "requirements"
QUEUE = QUEUE_DIR / "queue.jsonl"
SERVICE_SPLIT = "service"  # gold_bridge.load(QUEUE_DIR, ("service",))가 읽는 폴더
# 모델 추출 후보(tools/extract_queue_proposals_9b.py 결과). --proposals를 안 주면 이 폴더가 있을 때 읽는다.
# 30분 수집이 미검수 행을 다시 만들어도 모델 후보가 사라지지 않게 한다(2026-12-17)
PROPOSALS_DIR = QUEUE_DIR / "proposals"
SCHEMA_VERSION = "requirement-service-review-1.0"
SOURCE_FIELD = "service.eligibility_sections"

# 원문으로 쓰는 구역: (구역 종류, 조건 종류, 화면 이름). 앞 순서대로 이어 붙인다
SECTIONS = (("eligibility_api", "ELIGIBILITY", "신청 자격(공고 요약)"),
            ("att_eligibility", "ELIGIBILITY", "첨부 공고문 · 신청 자격"),
            ("att_exclusion", "EXCLUSION", "첨부 공고문 · 신청 제외 대상"))
SEPARATOR = "\n\n"
CONDITION_TYPES = {"ELIGIBILITY", "EXCLUSION"}  # 판정에 쓰는 종류. 우대·미분류는 gold_bridge가 옮기지 않는다
DONE_STATUSES = {"REVIEWED_COMPLETE", "CONFIRMED_NONE_IN_PROVIDED_TEXT"}
SOON_DAYS = 14
# 판정 일치율(KPI N-02) 측정용 파일럿 공고. 사람 판정(라벨 B)이 있어 검수하면 바로 다시 잴 수 있으므로 큐 맨 앞에 둔다
PILOT_ASSIGNMENT = ROOT / "data" / "goldset" / "pilot" / "pilot_assignment.csv"


def make_id(notice_id: str, kind: str, start: int, end: int, raw_text: str) -> str:
    """골든셋과 같은 결정적 조건 id(tools/ingest_condition_gold_reviews.make_id와 같다, 시험으로 확인).
    그 모듈은 jsonschema를 읽어 API 이미지에서 쓸 수 없어 여기 다시 둔다."""
    payload = json.dumps([notice_id, kind, start, end, raw_text], ensure_ascii=False, separators=(",", ":"))
    return "GOLD:" + base64.b32encode(hashlib.sha256(payload.encode("utf-8")).digest()[:15]).decode("ascii").rstrip("=")


# ---------- 원문 구성 ----------
def compose_source(chunks: Iterable[dict]) -> tuple[str, list[dict]]:
    """한 공고의 청크에서 자격·제외 구역을 골라 원문 하나로 잇는다. 청크 글은 고치지 않는다(근거 위치가 원문과 맞아야 한다)."""
    chunks = list(chunks)
    parts: list[str] = []
    segments: list[dict] = []
    seen: set[str] = set()
    pos = 0
    for kind, ctype, label in SECTIONS:
        for c in chunks:
            if c["section"].split("@")[0] != kind:
                continue
            text = c["text"]
            key = " ".join(text.split())
            if len(key) < 15 or key in seen:
                continue
            seen.add(key)
            if parts:
                pos += len(SEPARATOR)
            parts.append(text)
            segments.append({"chunk_id": c["chunk_id"], "section": c["section"], "label": label, "condition_type": ctype,
                             "start": pos, "end": pos + len(text)})
            pos += len(text)
    return SEPARATOR.join(parts), segments


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _unique_span(text: str, quote: str, lo: int = 0, hi: int | None = None) -> tuple[int, int] | None:
    """quote가 [lo, hi) 안에 정확히 한 번 있으면 위치. 여러 번이면 None(첫 위치를 고르지 않는다)."""
    hi = len(text) if hi is None else hi
    if not quote:
        return None
    first = text.find(quote, lo, hi)
    if first < 0 or text.find(quote, first + 1, hi) >= 0:
        return None
    return first, first + len(quote)


# ---------- 사전 채움 ----------
def rule_prefill(notice_id: str, source: str, source_text: str, segments: list[dict], extract=None, home: str | None = None) -> list[dict]:
    """구역마다 규칙 추출기를 돌려 근거 위치를 원문 기준으로 붙인다. 위치를 확정하지 못한 후보는 버린다."""
    if extract is None:
        from tools.graphrag.extract_req import extract  # 지역 사전을 읽으므로 쓸 때만 불러온다
    if home is None and source == "BIZINFO":
        from tools.graphrag.extract_req import home_region
        home = home_region(notice_id)  # 소관 기관 지역(결정 시트 1-3)
    qualitative_predicate = re.compile(
        r"(?:판매\s*가능|방송\s*가능|등급\s*이상|영업\s*중|등록(?:이\s*)?완료|"
        r"보유\s*(?:한|하고)|인증\s*(?:받은|보유)|수행\s*가능|관련(?:된|한|성)?|"
        r"포함(?:되어야|되는|된)|준비\s*중|판별결과.{0,12}있는|주소.{0,12}이전\s*가능|"
        r"이전\s*가능|이전해야|진출하고자|설립하고자|less\s+than\s+\d+\s+years?|"
        r"related(?:\s+to)?|wish\s+to|enter\s+(?:the\s+)?(?:Korean\s+)?market|"
        r"establish\s+(?:a\s+)?business|included\s+in|prepared\s+for|"
        r"determination\s+notice|registration\s+(?:is\s+)?completed|"
        r"move.{0,30}(?:address|headquarters))", re.IGNORECASE)
    out = []
    for seg in segments:
        seg_text = source_text[seg["start"]:seg["end"]]
        origin = "ATTACHMENT" if seg["section"].startswith("att_") else "API"
        kw = {"home": home} if home else {}
        for c in extract(seg_text, notice_id, source, origin, seg["section"], seg["condition_type"], **kw):
            span = _unique_span(source_text, c["evidence_text"], seg["start"] + c.get("char_start", 0), seg["end"])
            if span is None:
                continue
            phrase = None  # 조건 문구 위치(근거 문장 안의 좁은 위치). 채택하면 이 위치가 조건 근거가 된다
            if c.get("phrase_text"):
                at = seg["start"] + c["phrase_start"]
                if source_text[at:at + len(c["phrase_text"])] == c["phrase_text"]:
                    phrase = {"start_char": at, "end_char": at + len(c["phrase_text"])}
            out.append({"_seg": seg["start"], "candidate_id": f"RULE:{source_hash(json.dumps([notice_id, c['rule_id'], span], ensure_ascii=False))}",
                        "extraction_method": "rule", "rule_id": c["rule_id"], "condition_type": seg["condition_type"],
                        "attribute": c["attribute"], "operator": c["operator"], "value": c["value"], "concept": c.get("concept"),
                        "ambiguous": bool(c.get("ambiguous")), "raw_text": c["evidence_text"],
                        "evidence_reference": {"start_char": span[0], "end_char": span[1]},
                        "condition_reference": phrase, "condition_text": c.get("phrase_text") if phrase else None,
                        "logic_relation_status": "UNRESOLVED" if c["attribute"] == "qualitative_qualification" else None,
                        "review_status": "UNREVIEWED", "decision_possible": False})
        if seg["condition_type"] == "ELIGIBILITY":
            for line_match in re.finditer(r"\S[^\n]*", seg_text):
                pos, line = line_match.start(), line_match.group(0).rstrip()
                if not qualitative_predicate.search(line) or re.search(r"제외|신청\s*불가|지원\s*불가", line):
                    continue
                span = _unique_span(source_text, line, seg["start"] + pos, seg["end"])
                if span is None:
                    continue
                out.append({"_seg": seg["start"],
                            "candidate_id": f"RULE:{source_hash(json.dumps([notice_id, 'qualitative_eligibility', span], ensure_ascii=False))}",
                            "extraction_method": "rule", "rule_id": "qualitative_eligibility", "condition_type": "ELIGIBILITY",
                            "attribute": "qualitative_qualification", "operator": "REVIEW",
                            "value": {"predicate_text": line, "truth_value": None}, "concept": None, "ambiguous": False,
                            "raw_text": line, "evidence_reference": {"start_char": span[0], "end_char": span[1]},
                            "condition_reference": {"start_char": span[0], "end_char": span[1]},
                            "condition_text": line, "logic_relation_status": "UNRESOLVED",
                            "review_status": "UNREVIEWED", "decision_possible": False})
    return drop_repeats(out)


TERM_ATTRS = {"business_type", "company_size", "certification"}
_NORM = re.compile(r"[\s「」｢｣『』ㆍ·・]")


def _labels(value) -> set[str]:
    if not isinstance(value, dict):
        return set()
    return set(value.get("labels") or ([value["label"]] if value.get("label") else []))


def drop_repeats(cands: list[dict]) -> list[dict]:
    """한 공고 안에서 되풀이된 규칙 후보를 뺀다(사용자 결정 2026-12-01, 팀 검토 전).

    - 같은 속성·값·조건 문구가 다시 나오면(공고 요약과 첨부에 같은 문장) 처음 것만 남긴다. 구역 종류가 달라도 같다
    - 사업 형태·규모·인증 낱말이 같은 조건 종류에서 **앞 구역**이 잡은 목록 안의 값뿐이면(「…」에 따른 중소기업 → 뒤의 "중소기업",
      "중소ㆍ중견기업" → 뒤의 "중견기업") 같은 조건의 되풀이로 본다
    """
    kept, seen, terms = [], set(), {}
    for c in cands:
        seg = c.pop("_seg", None)
        if c.get("extraction_method") != "rule":
            kept.append(c)
            continue
        text = _NORM.sub("", c.get("condition_text") or c.get("raw_text") or "")
        key = (c["attribute"], json.dumps(c.get("value"), ensure_ascii=False, sort_keys=True), text)
        if key in seen:
            continue
        labels = _labels(c.get("value"))
        tkey = (c["attribute"], c["condition_type"])
        if c["attribute"] in TERM_ATTRS and labels and any(labels <= v for sg, v in terms.get(tkey, {}).items() if sg != seg):
            continue
        seen.add(key)
        if c["attribute"] in TERM_ATTRS:
            terms.setdefault(tkey, {}).setdefault(seg, set()).update(labels)
        kept.append(c)
    return kept


# 모델 후보 단위 표기 → 정답셋 단위 코드(임시 기본값 2026-11-28, 팀 검토 전). 금액은 원 단위로 바꾼다
UNIT_CODES = {"명": ("PERSON", 1), "인": ("PERSON", 1), "%": ("PERCENT", 1), "퍼센트": ("PERCENT", 1),
              "년": ("YEAR", 1), "세": ("YEAR", 1), "개월": ("MONTH", 1), "개": ("COUNT", 1), "건": ("COUNT", 1), "회": ("COUNT", 1),
              "원": ("KRW", 1), "천원": ("KRW", 10**3), "만원": ("KRW", 10**4), "백만원": ("KRW", 10**6),
              "천만원": ("KRW", 10**7), "억원": ("KRW", 10**8), "억": ("KRW", 10**8)}


def normalize_unit(value: Any, unit: str | None) -> tuple[Any, str | None]:
    """단위 표기를 코드로 바꾼다. 모르는 표기와 이미 코드인 값은 그대로 둔다."""
    code = UNIT_CODES.get((unit or "").replace(" ", ""))
    if code is None:
        return value, unit
    name, scale = code

    def scaled(v: Any) -> Any:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or scale == 1:
            return v
        out = v * scale
        return int(out) if float(out).is_integer() else out

    if isinstance(value, dict):  # BETWEEN {"lower": {"value": …}, "upper": …}
        value = {k: ({**b, "value": scaled(b.get("value"))} if isinstance(b, dict) else scaled(b)) for k, b in value.items()}
    elif isinstance(value, list):
        value = [scaled(v) for v in value]
    else:
        value = scaled(value)
    return value, name


def load_proposals(path: Path | None) -> dict[str, list[dict]]:
    """모델 추출 결과(condition v1.1 행: field·operator·value·condition_type·raw_text)를 공고별로 모은다. 폴더면 하위의
    predictions_after_validation.jsonl을 모두 읽는다."""
    if path is None:
        return {}
    files = sorted(path.rglob("predictions_after_validation.jsonl")) if path.is_dir() else [path]
    out: dict[str, list[dict]] = {}
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                out.setdefault(row["notice_id"], []).append(row)
    return out


def proposal_prefill(notice_id: str, source_text: str, proposals: list[dict]) -> tuple[list[dict], int]:
    """모델 후보를 이 원문에서 다시 찾는다(원문 층이 다를 수 있다). 정확히 한 번 나오면 위치를 붙인다.
    모델이 읽은 조각(source.span) 안에서도 여러 번 나오면, 모델이 원문 순서대로 답한다는 점을 써서 같은 조각 바로 앞 후보 뒤의
    첫 자리를 고르고 anchor_method="order"(추정)로 표시한다(사용자 결정·팀 검토 전, 2026-12-17). 그래도 못 찾으면 위치 없이 둔다."""
    out, unanchored = [], 0
    prev: tuple[tuple[int, int], int] | None = None  # (조각 범위, 바로 앞 후보 위치의 끝)
    for p in proposals:
        quote = (p.get("source") or {}).get("evidence_text") or p.get("raw_text") or ""
        hint = (p.get("source") or {}).get("span")  # 모델이 읽은 조각 범위. 같은 문구가 원문에 여러 번 나와도 그 안에서 찾는다
        piece = (int(hint[0]), int(hint[1])) if isinstance(hint, list) and len(hint) == 2 else None
        method = "unique"
        span = _unique_span(source_text, quote, *piece) if piece else None
        if span is None:
            span = _unique_span(source_text, quote)
        if span is None and piece and quote:
            lo = prev[1] if prev and prev[0] == piece else piece[0]
            at = source_text.find(quote, lo, piece[1])
            if at >= 0:
                span, method = (at, at + len(quote)), "order"
        if span is None:
            unanchored += 1
        elif piece:
            prev = (piece, span[1])
        value, unit = normalize_unit(p.get("value"), p.get("unit"))
        out.append({"candidate_id": f"LLM:{p.get('condition_id') or source_hash(quote)}", "extraction_method": "llm",
                    "condition_type": p.get("condition_type"), "attribute": p.get("field") or p.get("category_id"),
                    "operator": p.get("operator"), "value": value, "unit": unit, "unit_raw": p.get("unit"), "raw_text": quote,
                    "evidence_reference": {"start_char": span[0], "end_char": span[1]} if span else None,
                    "anchored": span is not None, **({"anchor_method": method} if span else {}),
                    "review_status": "UNREVIEWED", "decision_possible": False})
    return out, unanchored


# ---------- 우선순위 ----------
def pilot_ids(path: Path = PILOT_ASSIGNMENT) -> set[str]:
    """파일럿 배정표의 공고 ID. 없으면 빈 집합."""
    if not path.exists():
        return set()
    import csv

    with path.open(encoding="utf-8-sig", newline="") as f:
        return {r["notice_id"] for r in csv.DictReader(f) if r.get("notice_id")}


def priority(notice: dict, is_open: bool, today: str, focus: bool = False) -> tuple[tuple, list[str]]:
    """정렬 키와 사유. (판정 일치율 측정 공고) → 모집 중 → 마감 임박(14일) → 마감일 → 기간 없음 순.
    임시 기본값(2026-11-28, 팀 검토 전, 설계 문서 Q-2)."""
    reasons = ["판정 일치율 측정 공고(파일럿)"] if focus else []
    deadline = notice.get("deadline")
    soon = False
    if is_open:
        reasons.append("모집 중")
        if deadline:
            try:
                left = (date.fromisoformat(deadline[:10]) - date.fromisoformat(today)).days
                soon = 0 <= left <= SOON_DAYS
            except ValueError:
                pass
        if soon:
            reasons.append(f"마감 {SOON_DAYS}일 이내")
    else:
        reasons.append("마감·상태 미상")
    return (not focus, not is_open, not soon, deadline or "9999-99-99", notice["notice_id"]), reasons


def days_left(deadline: str | None, today: str) -> int | None:
    """마감까지 남은 날(D-day). 마감일이 없거나 읽지 못하면 None, 지났으면 음수."""
    if not deadline:
        return None
    try:
        return (date.fromisoformat(str(deadline)[:10]) - date.fromisoformat(today)).days
    except ValueError:
        return None


def _ts(v: Any) -> float:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() if v else 0.0
    except ValueError:
        return 0.0


def service_order(rows: list[dict], info: dict[str, dict] | None, today: str) -> list[dict]:
    """검수가 서비스에 빨리 보탬이 되는 순서(목록 API의 sort=priority, 2026-12-01 임시 기본값·팀 검토 전).

    1) 모집 중이고 마감일이 남은 공고: 마감이 가까운 순 → 2) 모집 중·상시(마감일 없음) → 3) 마감·상태 미상.
    같은 묶음 안에서는 조회수(view_count가 있을 때만, 많은 순) → 수집 시각(fetched_at) 늦은 순 → notice_id.
    `info`는 공고 ID별 최신 값(엔진 공고의 is_open·deadline·fetched_at·view_count). 없으면 큐 행의 값을 쓴다.
    행을 바꾸지 않고 `d_day`·`fetched_at`·`view_count`·`is_open`·`deadline`을 덧붙인 새 dict 목록을 돌려준다.
    """
    out = []
    for r in rows:
        n = (info or {}).get(r["notice_id"]) or {}
        deadline = n.get("deadline", r.get("deadline"))
        is_open = bool(n["is_open"] if "is_open" in n else r.get("is_open"))
        left = days_left(deadline, today)
        if is_open and left is not None and left < 0:
            is_open = False  # 엔진 스냅샷 뒤 마감이 지난 공고
        view = n.get("view_count", r.get("view_count"))
        fetched = n.get("fetched_at", r.get("fetched_at"))
        group = 0 if is_open and left is not None else 1 if is_open else 2
        key = (group, left if group == 0 else 0, -(view if isinstance(view, (int, float)) else -1), -_ts(fetched), r["notice_id"])
        out.append((key, {**r, "is_open": is_open, "deadline": deadline, "d_day": left, "view_count": view, "fetched_at": fetched}))
    out.sort(key=lambda x: x[0])
    return [r for _, r in out]


# ---------- 큐 만들기 ----------
def queue_row(notice: dict, chunks: list[dict], is_open: bool, today: str, proposals: list[dict] | None = None,
              extract=None, focus: bool = False, policy: dict | None = None) -> dict | None:
    source_text, segments = compose_source(chunks)
    if not source_text:
        return None
    nid = notice["notice_id"]
    cands = rule_prefill(nid, notice.get("source", ""), source_text, segments, extract)
    llm, unanchored = proposal_prefill(nid, source_text, proposals or [])
    key, reasons = priority(notice, is_open, today, focus)
    row = {"schema_version": SCHEMA_VERSION, "record_type": "requirement_service_review", "dataset_split": "SERVICE",
            "notice_id": nid, "title": notice.get("title"), "source_system": notice.get("source"),
            "detail_url": notice.get("detail_url"), "is_open": is_open, "deadline": notice.get("deadline"),
            "priority_reasons": reasons, "_sort": list(key),
            "source_field": SOURCE_FIELD, "source_text": source_text, "source_hash": source_hash(source_text),
            "segments": segments, "prefill_candidates": cands + llm, "prefill_unanchored": unanchored,
            "gold_conditions": [], "missed_condition_candidates": [], "gold_logic_roots": [],
            "whole_notice_conditions_complete": False, "review_status": "UNREVIEWED", "adjudication_status": "PENDING",
            "reviewer": None, "reviewed_at": None, "review_comment": "", "stale_source": False}
    if policy is not None:  # 자동 분류(tools/auto_review.py): 후보·행에 단계(GREEN·YELLOW·RED)를 붙인다
        from tools.auto_review import triage_row
        triage_row(row, policy)
    return row


def touched(row: dict) -> bool:
    """사람이 손댄 행인가. 이런 행은 다시 build해도 덮어쓰지 않는다."""
    return (row.get("review_status") != "UNREVIEWED" or row.get("adjudication_status") != "PENDING"
            or bool(row.get("gold_conditions")) or bool(row.get("missed_condition_candidates")) or bool(row.get("reviewer")))


def merge(new_rows: list[dict], old_rows: list[dict]) -> tuple[list[dict], Counter]:
    old = {r["notice_id"]: r for r in old_rows}
    stats: Counter = Counter()
    out = []
    for r in new_rows:
        prev = old.pop(r["notice_id"], None)
        if prev is None:
            stats["added"] += 1
            out.append(r)
        elif touched(prev):
            stats["kept_reviewed"] += 1
            if prev.get("source_hash") != r["source_hash"] and not prev.get("stale_source"):
                prev = {**prev, "stale_source": True}
                stats["marked_stale"] += 1
            out.append({**prev, "_sort": r["_sort"], "is_open": r["is_open"], "priority_reasons": r["priority_reasons"]})
        else:
            stats["refreshed"] += 1
            out.append(r)
    for prev in old.values():  # 이번 대상에서 빠진 공고: 손댄 행만 남긴다(검수 기록 보존)
        if touched(prev):
            stats["kept_outside_scope"] += 1
            out.append(prev)
        else:
            stats["dropped"] += 1
    out.sort(key=lambda r: r["_sort"])
    for i, r in enumerate(out, 1):
        r["priority_rank"] = i
    return out, stats


def build(engine=None, *, open_only: bool = False, limit: int | None = None, proposals_path: Path | None = None,
          queue: Path = QUEUE, today: str | None = None) -> dict:
    if engine is None:
        from tools.graphrag.engine import TODAY, Engine
        engine = Engine()
        today = today or TODAY
    today = today or date.today().isoformat()
    by: dict[str, list[dict]] = {}
    for c in engine.chunks:
        by.setdefault(c["notice_id"], []).append(c)
    if proposals_path is None and queue == QUEUE and PROPOSALS_DIR.is_dir():
        proposals_path = PROPOSALS_DIR
    proposals = load_proposals(proposals_path)
    focus = pilot_ids()
    from tools.auto_review import load_policy, write_auto
    policy = load_policy()
    rows, skipped = [], Counter()
    for n in engine.notices:
        if n.get("text_requirements", "unparsed") == "reviewed":
            skipped["already_reviewed"] += 1
            continue
        is_open = engine.is_open(n)
        if open_only and not is_open and n["notice_id"] not in focus:
            skipped["closed"] += 1
            continue
        row = queue_row(n, by.get(n["notice_id"], []), is_open, today, proposals.get(n["notice_id"]), focus=n["notice_id"] in focus,
                        policy=policy)
        if row is None:
            skipped["no_source_text"] += 1
            continue
        rows.append(row)
    rows.sort(key=lambda r: r["_sort"])
    if limit:
        rows = rows[:limit]
    merged, stats = merge(rows, read_jsonl(queue))
    write_jsonl(queue, merged)
    try:
        (queue.parent / SERVICE_SPLIT).mkdir(parents=True, exist_ok=True)
        auto = write_auto(merged, queue.parent / SERVICE_SPLIT, policy)
    except OSError as e:  # 자동 확인 파일을 못 써도 검수 큐는 그대로 낸다(엔진은 옛 파일·사람 검수만 읽는다)
        auto = {"policy": policy.get("version"), "enabled": False, "untouched_rows": None, "row_tiers": {}, "auto_rows": 0,
                "auto_conditions": 0, "human_needed": None, "rejected_count": 0, "error": type(e).__name__}
    report = {"built_at": datetime.now().isoformat(timespec="seconds"), "queue": str(queue.relative_to(ROOT)) if queue.is_relative_to(ROOT) else str(queue),
              "rows": len(merged), "candidates_this_run": len(rows), "skipped": dict(skipped), "merge": dict(stats),
              "prefill": dict(Counter(c["extraction_method"] for r in rows for c in r["prefill_candidates"])),
              "prefill_unanchored_llm": sum(r["prefill_unanchored"] for r in rows),
              "by_source": dict(Counter(r["source_system"] for r in rows)), "open": sum(r["is_open"] for r in rows),
              "pilot_first": sum(1 for r in rows if r["notice_id"] in focus),
              "auto_review": {k: auto[k] for k in ("policy", "enabled", "untouched_rows", "row_tiers", "auto_rows", "auto_conditions",
                                                   "human_needed", "rejected_count", "error") if k in auto}}
    (queue.parent / "queue_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


# ---------- 검수 결과 반영 ----------
def check_row(row: dict) -> list[str]:
    """VERIFIED 행 검사. 문제 목록(비면 통과)."""
    from tools.graphrag.reviewed_strength import strength_error
    errs = []
    if row.get("stale_source"):
        errs.append("원문이 바뀐 뒤 다시 검수하지 않음(stale_source)")
    if not row.get("reviewer") or not row.get("reviewed_at"):
        errs.append("검수자·검수 시각 없음")
    else:
        try:
            datetime.fromisoformat(str(row["reviewed_at"]).replace("Z", "+00:00"))
        except ValueError:
            errs.append("검수 시각 형식 오류")
    if row.get("adjudication_status") not in DONE_STATUSES:
        errs.append(f"검수 결과 상태가 완료가 아님({row.get('adjudication_status')})")
    if row.get("source_hash") != source_hash(row.get("source_text", "")):
        errs.append("원문이 큐를 만든 뒤 바뀜(source_hash 불일치)")
    has_attachment_citation = any(c.get("source_artifact_ref") for c in
                                  row.get("gold_conditions", []) + row.get("missed_condition_candidates", []))
    if row.get("source_artifacts") or has_attachment_citation:
        from tools.graphrag.source_provenance import validate_official_source_review
        source_check = validate_official_source_review(row)
        if not source_check["valid"]:
            errs.append(f"공식 첨부 원문 검증 실패({source_check['reason']})")
    conds = row.get("gold_conditions", []) + row.get("missed_condition_candidates", [])
    if row.get("adjudication_status") == "CONFIRMED_NONE_IN_PROVIDED_TEXT" and conds:
        errs.append("'원문에 조건 없음'인데 조건이 있음")
    all_ids = {c.get("gold_condition_id") for c in conds if c.get("gold_condition_id")}
    ids = set()
    text = row.get("source_text", "")
    for c in conds:
        # A row may carry item-level decisions: reviewed atoms are ingested while
        # other atoms and their unreviewed relation trees remain on hold in queue.
        if c.get("review_status") != "VERIFIED":
            continue
        ref = c.get("evidence_reference") or {}
        s, e = ref.get("start_char"), ref.get("end_char")
        from tools.graphrag.source_provenance import _span_matches_quote
        if (not isinstance(s, int) or not isinstance(e, int) or not (0 <= s < e <= len(text))
                or not _span_matches_quote(text, s, e, c.get("raw_text", ""))):
            errs.append(f"근거 위치가 원문과 다름({c.get('gold_condition_id')})")
            continue
        if c.get("condition_type") not in CONDITION_TYPES | {"PREFERENCE", "UNCLASSIFIED"}:
            errs.append(f"조건 종류 오류({c.get('condition_type')})")
        if c.get("gold_condition_id") != make_id(row["notice_id"], c.get("condition_type"), s, e, c.get("raw_text")):
            errs.append(f"조건 id가 규칙과 다름({c.get('gold_condition_id')})")
        if c.get("review_status") != "VERIFIED":
            errs.append(f"검수하지 않은 조건({c.get('gold_condition_id')})")
        strength_issue = strength_error(c)
        if strength_issue:
            errs.append(f"{strength_issue}({c.get('gold_condition_id')})")
        if c.get("gold_condition_id") in ids:
            errs.append(f"조건 id 중복({c.get('gold_condition_id')})")
        ids.add(c.get("gold_condition_id"))
    for root in row.get("gold_logic_roots", []):
        # Preserve reference integrity for reviewed and pending trees alike.
        # Unreviewed logic is retained for follow-up and does not block atoms.
        missing = [x for x in _refs(root) if x not in all_ids]
        if missing:
            errs.append(f"논리가 없는 조건을 가리킴({missing[0]})")
    if row.get("adjudication_status") != "CONFIRMED_NONE_IN_PROVIDED_TEXT" and not ids:
        errs.append("검수 완료된 조건이 없음")
    return errs


def _refs(node: dict) -> list[str]:
    if node.get("node_type") == "CONDITION_REF":
        return [node.get("condition_id")]
    return [x for c in node.get("children", []) for x in _refs(c)]


def _logic_root_reviewed(node: dict) -> bool:
    """A SERVICE logic root is ingestible only when every group is VERIFIED."""
    if node.get("node_type") == "CONDITION_REF":
        return bool(node.get("condition_id"))
    if node.get("node_type") != "LOGICAL_GROUP" or node.get("review_status") != "VERIFIED":
        return False
    children = node.get("children") or []
    operator = node.get("operator")
    if operator not in {"AND", "OR", "NOT", "UNRESOLVED"} or not children:
        return False
    if operator == "NOT" and len(children) != 1:
        return False
    if operator in {"AND", "OR"} and len(children) < 2:
        return False
    return all(_logic_root_reviewed(child) for child in children)


def ingest(queue: Path = QUEUE, out_dir: Path | None = None, rows: list[dict] | None = None) -> dict:
    """검수 완료 행을 판정 입력으로 내보낸다. rows를 주면(Supabase 큐) 파일 대신 그것을 쓴다."""
    out_dir = out_dir or (queue.parent / SERVICE_SPLIT)
    rows = read_jsonl(queue) if rows is None else rows
    cond_rows, logic_rows, rejected, unreviewed_logic_omitted = [], [], [], []
    for r in rows:
        if r.get("review_status") != "VERIFIED":
            continue
        errs = check_row(r)
        if errs:
            rejected.append({"notice_id": r["notice_id"], "errors": errs})
            continue
        reviewed_conditions = [c for c in r.get("gold_conditions", []) if c.get("review_status") == "VERIFIED"]
        reviewed_missed = [c for c in r.get("missed_condition_candidates", []) if c.get("review_status") == "VERIFIED"]
        cond_rows.append({"notice_id": r["notice_id"], "source_field": r["source_field"],
                          "source_text": r.get("source_text", ""),
                          "source_system": r.get("source_system"), "detail_url": r.get("detail_url"),
                          "title": r.get("title"), "source_manifest": r.get("source_manifest"),
                          "source_artifacts": r.get("source_artifacts", []),
                          "gold_conditions": reviewed_conditions,
                          "missed_condition_candidates": reviewed_missed,
                          "reviewer": r["reviewer"], "reviewed_at": r["reviewed_at"], "adjudication_status": r["adjudication_status"],
                          "whole_notice_conditions_complete": bool(r.get("whole_notice_conditions_complete")),
                          "source_hash": r["source_hash"], "review_comment": r.get("review_comment", "")})
        roots = r.get("gold_logic_roots") or []
        reviewed_ids = {c.get("gold_condition_id") for c in reviewed_conditions + reviewed_missed}
        applicable_roots = [root for root in roots
                            if _logic_root_reviewed(root) and set(_refs(root)) <= reviewed_ids]
        if applicable_roots:
            logic_rows.append({"notice_id": r["notice_id"], "gold_logic_roots": applicable_roots})
        if roots and len(applicable_roots) != len(roots):
            unreviewed_logic_omitted.append(r["notice_id"])
    write_jsonl(out_dir / "reviewed_condition_gold.jsonl", cond_rows)
    write_jsonl(out_dir / "reviewed_logic_gold.jsonl", logic_rows)
    report = {"ingested_at": datetime.now().isoformat(timespec="seconds"), "queue_rows": len(rows),
              "verified": len(cond_rows) + len(rejected), "applied": len(cond_rows), "rejected": rejected,
              "whole_notice_complete": sum(1 for r in cond_rows if r["whole_notice_conditions_complete"]),
              "with_logic": len(logic_rows), "unreviewed_logic_omitted": unreviewed_logic_omitted}
    (out_dir / "ingest_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def status(queue: Path = QUEUE) -> dict:
    rows = read_jsonl(queue)
    return {"rows": len(rows), "review_status": dict(Counter(r.get("review_status") for r in rows)),
            "adjudication_status": dict(Counter(r.get("adjudication_status") for r in rows)),
            "stale": sum(1 for r in rows if r.get("stale_source")), "open": sum(1 for r in rows if r.get("is_open")),
            "top10": [{"rank": r.get("priority_rank"), "notice_id": r["notice_id"], "title": r.get("title"),
                       "reasons": r.get("priority_reasons")} for r in rows[:10]]}


# ---------- 입출력 ----------
def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--open-only", action="store_true")
    b.add_argument("--limit", type=int)
    b.add_argument("--proposals", type=Path, help="모델 추출 결과(predictions_after_validation.jsonl 또는 그 상위 폴더)")
    sub.add_parser("ingest")
    sub.add_parser("status")
    a = p.parse_args(argv)
    if a.cmd == "build":
        res = build(open_only=a.open_only, limit=a.limit, proposals_path=a.proposals)
    elif a.cmd == "ingest":
        res = ingest()
    else:
        res = status()
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
