"""정정 공고 비교(요구 FR-N11, 명세 M-05의 requirement_diff·impact). 화면 /admin/changes.

이전 판을 얻는 곳은 두 군데다. 어디에도 없으면 '이전 판 없음'이라고만 하고 지어내지 않는다.
- STORED: 파이프라인이 교체 직전에 남긴 예전 판(tools/pipeline/notice_changes.py). 원문·조건·판정을 모두 비교한다
- REVIEW_ONLY: 검수 큐에 남은 '검수 당시 원문과 검수한 조건'(stale_source). 접수 항목이 없어 판정은 비교하지 않는다
- NONE: 수집 기록에는 바뀐 공고로 나오지만 예전 글이 없다

판정은 두 판 모두 지금 규칙과 같은 기준일로 다시 낸다. 규칙은 tools/graphrag의 것을 불러 쓰기만 한다.
영향은 지어낸 대표 프로필로만 본다. 실제 사용자의 조건은 읽지 않는다.
"""
from __future__ import annotations

import logging
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from types import SimpleNamespace

from tools.pipeline import notice_changes as versions

log = logging.getLogger("jiwongak.changes")

STATES = {"STORED": "이전 판 있음", "REVIEW_ONLY": "검수 당시 원문만 있음", "NONE": "이전 판 없음"}
FIELD_LABELS = {"title": "공고 이름", "application_start": "접수 시작", "application_end": "접수 마감", "category_major": "분야",
                "eligibility_text": "신청 자격", "exclusion_text": "신청 제외 대상", "support_text": "지원 내용", "apply_method_text": "신청 방법",
                "body_text": "공고 내용", "evaluation_text": "평가 방법", "region_concept_ids": "지역", "structured": "신청 양식의 조건 항목",
                "source_text": "자격 원문"}
ATTR = {"region": "사업장 소재지", "business_age": "업력", "founder_age": "대표자 나이", "applicant_type": "신청 대상", "business_type": "기업 유형",
        "certification": "인증·확인서", "employee_count": "상시 근로자 수", "revenue": "매출액", "industry": "업종"}
OP = {"LT": "미만", "LTE": "이하", "GT": "초과", "GTE": "이상", "NOT_IN": "제외"}
UNIT = {"YEAR": "년", "YEARS": "년", "MONTH": "개월", "PERSON": "명", "KRW": "원"}
TABLE_ATTR = {"business_age_years": "business_age", "representative_age": "founder_age", "employees": "employee_count", "revenue_eok": "revenue",
              "pre_founder_only": "applicant_type"}
TABLE_UNIT = {"business_age_years": "년", "representative_age": "세", "employees": "명", "revenue_eok": "억원"}
BASIS = {"HUMAN": "사람이 검수한 조건", "TABLE": "자동 판정이 읽은 조건", "AUTO": "자동 확인된 조건", "NONE": "본문 조건 없음(신청 양식 항목만)"}

# 지어낸 신청자. 지역·업력·규모·인증이 서로 다르게 골랐다. 실제 기업이 아니다
PROFILES = (
    ("서울 예비창업자", "서울 강남구, 사업자등록 전, 만 29세", "서울특별시 강남구",
     {"business_age_years": 0, "pre_founder": True, "founder_age": 29, "applicant_type": ["일반인"], "certifications": [], "business_types": []}),
    ("부산 2년 차 소상공인", "부산 사상구, 업력 2년, 만 45세, 3명, 매출 2억 원", "부산광역시 사상구",
     {"business_age_years": 2, "pre_founder": False, "founder_age": 45, "applicant_type": ["일반기업"], "sme_status": "certified",
      "certifications": [], "business_types": ["소상공인"], "employees": 3, "revenue_krw": 2e8}),
    ("경기 6년 차 벤처기업", "경기 수원시, 업력 6년, 만 38세, 25명, 매출 40억 원", "경기도 수원시",
     {"business_age_years": 6, "pre_founder": False, "founder_age": 38, "applicant_type": ["일반기업"], "sme_status": "certified",
      "certifications": ["벤처기업", "기업부설연구소"], "business_types": [], "employees": 25, "revenue_krw": 4e9}),
    ("대전 1년 차 청년기업", "대전 유성구, 업력 1년, 만 27세, 2명, 매출 5천만 원", "대전광역시 유성구",
     {"business_age_years": 1, "pre_founder": False, "founder_age": 27, "applicant_type": ["일반기업", "1인 창조기업"], "sme_status": "certified",
      "certifications": [], "business_types": [], "employees": 2, "revenue_krw": 5e7}),
    ("전남 12년 차 사회적기업", "전남 여수시, 업력 12년, 만 55세, 15명, 매출 12억 원", "전라남도 여수시",
     {"business_age_years": 12, "pre_founder": False, "founder_age": 55, "applicant_type": ["일반기업"], "sme_status": "certified",
      "certifications": ["사회적기업"], "business_types": ["협동조합"], "employees": 15, "revenue_krw": 1.2e9}),
)


@dataclass
class Side:
    """한 판. notice는 판정 엔진 입력, table은 자동 판정이 읽은 표(없으면 None)."""

    notice: dict
    text: str
    table: dict | None = None


# ---------- 저장한 판 ----------
class ChangeStore:
    """예전 판 파일. 목록에 필요한 값만 메모리에 두고, 한 공고를 볼 때만 파일에서 전체를 읽는다."""

    def __init__(self, path: Path = versions.STORE):
        self.path, self._lock = path, threading.Lock()
        self._mtime: float | None = None
        self._index: list[dict] = []

    def index(self) -> list[dict]:
        with self._lock:
            mtime = self.path.stat().st_mtime if self.path.exists() else None
            if mtime != self._mtime:
                self._index = [{k: r[k] for k in ("version_id", "notice_id", "source_system", "title", "detected_at", "changed")}
                               for r in versions.read_store(self.path)]
                self._mtime = mtime
            return list(self._index)

    def of(self, notice_id: str) -> list[dict]:
        """오래된 순."""
        return [r for r in versions.read_store(self.path) if r["notice_id"] == notice_id] if any(x["notice_id"] == notice_id for x in self.index()) else []


def listing(store: ChangeStore, queue_rows: list[dict], raw: dict[str, dict], open_ids: set[str]) -> list[dict]:
    """바뀐 공고 목록. 바뀐 때를 아는 것이 최근 순으로 앞에 온다."""
    latest: dict[str, dict] = {}
    count: Counter = Counter()
    for r in store.index():
        latest[r["notice_id"]] = r
        count[r["notice_id"]] += 1

    def item(nid: str, state: str, title, source, changed=(), at=None) -> dict:
        return {"notice_id": nid, "title": title, "source_system": source, "state": state, "detected_at": at, "versions": count[nid],
                "changed": [FIELD_LABELS.get(k, k) for k in changed], "is_open": nid in open_ids}

    out = [item(nid, "STORED", (raw.get(nid) or {}).get("title") or r["title"], r["source_system"], r["changed"], r["detected_at"])
           for nid, r in latest.items()]
    out.sort(key=lambda x: x["detected_at"], reverse=True)
    seen = set(latest)
    for r in queue_rows:
        if r.get("stale_source") and r["notice_id"] not in seen:
            seen.add(r["notice_id"])
            out.append(item(r["notice_id"], "REVIEW_ONLY", r.get("title"), r.get("source_system"), ["source_text"]))
    rest = [item(nid, "NONE", n.get("title"), n.get("source_system")) for nid, n in raw.items() if (n.get("version") or 1) > 1 and nid not in seen]
    return out + sorted(rest, key=lambda x: (not x["is_open"], x["notice_id"]))


# ---------- 조건 ----------
def _number(v) -> str:
    return f"{v:,.10g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)


def _value_text(op: str | None, value, unit: str) -> str:
    if isinstance(value, list) and op == "BETWEEN" and len(value) == 2:
        return f"{_number(value[0])}~{_number(value[1])}{unit}"
    if isinstance(value, dict) and ("lower" in value or "upper" in value):
        ends = [(value.get(k) or {}) for k in ("lower", "upper")]
        return "~".join(_number(e["value"]) if e.get("value") is not None else "" for e in ends) + unit
    body = ", ".join(map(_number, value)) if isinstance(value, list) else _number(value)
    return " ".join(x for x in (body + (unit if not isinstance(value, list) else ""), OP.get(op or "", "")) if x)


def _condition(layer: str, attribute: str | None, text: str, evidence: str = "", exclusion: bool = False) -> dict:
    return {"layer": layer, "attribute": attribute or "other", "label": ("제외: " if exclusion else "") + ATTR.get(attribute or "", "그 밖의 조건"),
            "text": " ".join(str(text).split()), "evidence": " ".join(str(evidence or "").split())}


def _from_gold(c: dict) -> dict:
    """엔진 조건(to_condition)과 검수 큐의 조건 행을 같은 모양으로."""
    attribute = c.get("attribute")
    if attribute is None:
        from tools.graphrag.gold_bridge import FIELD_ATTR

        field = c.get("field") or c.get("category")
        attribute = FIELD_ATTR.get(field, (field or "other").lower())
    value = c["raw_value"] if "raw_value" in c else c.get("value")
    evidence = c.get("evidence") or c.get("raw_text") or ""
    known = attribute in ATTR and value not in (None, "", []) and not isinstance(value, bool)
    unit = str(c.get("unit") or "")
    return _condition("body", attribute if attribute in ATTR else "other",
                      _value_text(c.get("operator"), value, "세" if attribute == "founder_age" and unit else UNIT.get(unit.upper(), unit)) if known else evidence, evidence,
                      bool(c.get("negate") or c.get("condition_type") == "EXCLUSION"))


def _from_table(table: dict) -> list[dict]:
    """자동 판정은 원문을 세 번 읽는다. 두 번 이상 나온 조건만 보인다(한 번만 나온 것은 읽기의 흔들림일 수 있다)."""
    reads = [t for t in table.get("tables") or [] if t]
    seen: dict[tuple, dict] = {}
    count: Counter = Counter()
    for t in reads:
        once = {}
        for c in [*t["common"], *(x for track in t["tracks"] for x in track["conditions"])]:
            if c["when"] != "now":
                continue
            attribute, unit = TABLE_ATTR.get(c["kind"], c["kind"]), TABLE_UNIT.get(c["kind"], "")
            if c["kind"] in TABLE_UNIT:
                ends = [(f"{_number(c['min'])}{unit} {'이상' if c['min_include'] else '초과'}" if c["min"] is not None else ""),
                        (f"{_number(c['max'])}{unit} {'이하' if c['max_include'] else '미만'}" if c["max"] is not None else "")]
                text = " ".join(x for x in ends if x) or c["quote"]
            else:
                text = "예비창업자" if c["kind"] == "pre_founder_only" else ", ".join(sorted(c["values"])) if c["kind"] != "other" and c["values"] else c["quote"]
            item = _condition("body", attribute, text, c["quote"])
            once.setdefault((item["attribute"], _key(item["text"])), item)
        for k, item in once.items():
            seen.setdefault(k, item)
            count[k] += 1
    return [item for k, item in seen.items() if count[k] >= min(2, len(reads))]


def conditions(side: Side) -> tuple[list[dict], str]:
    """(조건 목록, 본문 조건의 출처)."""
    out = []
    for c in side.notice.get("conditions") or []:  # 신청 양식 항목. 근거가 '항목=원래 값' 모양이다
        out.append(_condition("form", c["attribute"], str(c.get("evidence") or "").partition("=")[2] or "값 있음"))
    gold = [_from_gold(c) for g in side.notice.get("gold_requirements") or [] for c in g["conditions"]]
    method = (side.notice.get("gold_review") or {}).get("verification_method")
    if side.table is not None and method != "HUMAN":
        return out + _from_table(side.table), "TABLE"
    if side.notice.get("gold_review"):
        return out + list({(x["label"], _key(x["text"])): x for x in gold}.values()), "HUMAN" if method == "HUMAN" else "AUTO"
    return out, "NONE"


SAME_NAME = {"중구", "동구", "서구", "남구", "북구", "강서구", "고성군", "광주시"}  # 여러 시도에 있어 이름만으로는 같은 곳인지 모른다


def _same_text(a: dict, b: dict) -> bool:
    """같은 조건인가. 지역은 '당진시'와 '충청남도 당진시'처럼 시도를 적었는지만 다르면 같다."""
    x, y = a["text"], b["text"]
    if _key(x) == _key(y):
        return True
    short, long = sorted((x.split(), y.split()), key=len)
    return a["attribute"] == "region" and len(short) == 1 and len(long) == 2 and short[0] == long[1] and short[0] not in SAME_NAME


def _key(text: str) -> str:
    return re.sub(r"[\s,.·ㆍ:;()「」\[\]-]+", "", text)


def diff_conditions(old: list[dict], new: list[dict], body: bool = True) -> list[dict]:
    """조건을 나란히. change: SAME·CHANGED·REMOVED·ADDED, 본문 조건을 견줄 수 없으면(body=False) NOT_COMPARED."""
    def group(c: dict) -> tuple:
        return c["layer"], c["label"], c["attribute"]

    pairs: list[tuple[str, dict | None, dict | None]] = []
    left, right = list(old), list(new)
    if not body:
        pairs += [("NOT_COMPARED", c, None) for c in old if c["layer"] == "body"] + [("NOT_COMPARED", None, c) for c in new if c["layer"] == "body"]
        left, right = ([c for c in x if c["layer"] != "body"] for x in (left, right))
    for c in list(left):
        same = next((d for d in right if group(d) == group(c) and _same_text(c, d)), None)
        if same:
            left.remove(c)
            right.remove(same)
            pairs.append(("SAME", c, same))
    waiting: dict[tuple, list[dict]] = defaultdict(list)
    for d in right:
        waiting[group(d)].append(d)
    for c in left:
        rest = waiting[group(c)]
        if c["attribute"] == "other":  # 글로 된 조건은 비슷할 때만 '바뀜'으로 짝짓는다
            best = max(rest, key=lambda d: SequenceMatcher(None, c["text"], d["text"]).ratio(), default=None)
            best = best if best and SequenceMatcher(None, c["text"], best["text"]).ratio() >= 0.6 else None
        else:
            best = rest[0] if rest else None
        if best:
            rest.remove(best)
        pairs.append(("CHANGED" if best else "REMOVED", c, best))
    pairs += [("ADDED", None, d) for rest in waiting.values() for d in rest]
    order = {"CHANGED": 0, "REMOVED": 1, "ADDED": 2, "NOT_COMPARED": 3, "SAME": 4}

    def cell(c: dict | None) -> dict | None:
        return c and {"text": c["text"], "evidence": c["evidence"] if _key(c["evidence"]) != _key(c["text"]) else ""}
    return [{"change": kind, "label": (a or b)["label"], "layer": (a or b)["layer"], "old": cell(a), "new": cell(b)}
            for kind, a, b in sorted(pairs, key=lambda x: order[x[0]])]


def diff_text(old: str, new: str, context: int = 1) -> list[dict]:
    """줄마다 same·removed·added. 같은 글이면 빈 목록. 바뀌지 않은 긴 부분은 skip(줄 수)으로 줄인다."""
    a, b = ([" ".join(x.split()) for x in t.split("\n") if x.strip()] for t in (old, new))
    out: list[dict] = []

    def add(op: str, lines: list[str]) -> None:
        out.extend({"op": op, "text": x, "count": 1} for x in lines)

    if a == b:
        return []
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    for n, (op, i1, i2, j1, j2) in enumerate(blocks):
        if op != "equal":
            add("removed", a[i1:i2])
            add("added", b[j1:j2])
            continue
        head, tail = context if n else 0, context if n < len(blocks) - 1 else 0
        if i2 - i1 <= head + tail + 1:
            add("same", a[i1:i2])
        else:
            add("same", a[i1:i1 + head])
            out.append({"op": "skip", "text": "", "count": i2 - i1 - head - tail})
            add("same", a[i2 - tail:i2] if tail else [])
    return out


# ---------- 판정 ----------
def _overlay(engine, side: Side):
    """이 판의 자동 판정. 엔진에서 자동 판정이 꺼져 있거나 표가 없으면 None."""
    if side.table is None or getattr(engine, "auto_table", None) is None:
        return None
    from tools.auto_table import judges

    from .auto_table_verdict import Overlay

    nid = side.notice["notice_id"]
    made, _ = judges([side.table], engine.reference_date)
    return Overlay(SimpleNamespace(by_id={nid: side.notice}, rg=engine.rg, reference_date=engine.reference_date), made) if made else None


def _judge(engine, side: Side, overlay, prof) -> dict:
    """서비스의 판정 순서(api/services/eligibility.py judge_notice)와 같다. 공고 하나를 엔진 밖에서 받는 것만 다르다."""
    from tools.graphrag import provisional
    from tools.graphrag.evaluator import basic_conditions_met, evaluate_notice

    r = provisional.apply(evaluate_notice(side.notice, prof, engine.rg, today=engine.reference_date))
    if overlay is not None:
        r = overlay.apply(r, prof)
    why = list(dict.fromkeys(" ".join(c.reason.split()) for s in ("UNSATISFIED", "UNKNOWN") for c in r["conditions"] if c.status == s))
    return {"verdict": r["verdict"], "basic_met": basic_conditions_met(r), "reasons": [x[:160] for x in why[:2]]}


def impact(engine, old: Side, new: Side) -> list[dict]:
    from tools.graphrag.evaluator import Profile
    from tools.graphrag.label_eval import resolve_region

    overlays = [_overlay(engine, s) for s in (old, new)]
    out = []
    for name, desc, region, facts in PROFILES:
        prof = Profile(region=resolve_region(region)[0], **facts)
        a, b = (_judge(engine, s, o, prof) for s, o in zip((old, new), overlays))
        out.append({"name": name, "description": desc, "old": a, "new": b,
                    "changed": (a["verdict"], a["basic_met"]) != (b["verdict"], b["basic_met"])})
    return out


# ---------- 한 공고 비교 ----------
def _live_table(nid: str, text: str, path: Path | None = None) -> dict | None:
    from tools.requirement_review_queue import source_hash

    from .auto_table_verdict import DEFAULT

    return next((r for r in versions.read_lines(path or DEFAULT) if r["notice_id"] == nid and r.get("source_hash") == source_hash(text)), None)


def live_side(engine, nid: str) -> Side | None:
    """지금 서비스가 쓰는 판."""
    from tools.requirement_review_queue import compose_source

    n = engine.by_id.get(nid)
    if n is None:
        return None
    chunks = getattr(engine, "_all_chunks", None) or engine.chunks
    text = compose_source(c for c in chunks if c["notice_id"] == nid)[0]
    used = nid in (getattr(getattr(engine, "auto_table", None), "judges", None) or {})
    return Side(n, text, _live_table(nid, text) if used else None)


def compare(engine, store: ChangeStore, nid: str, queue_row: dict | None, raw_row: dict | None, version_id: str | None = None) -> dict | None:
    """비교 결과. 공고도 예전 판도 없으면 None. version_id를 주면 그 판과 그다음 판을 견준다."""
    kept = store.of(nid)
    at = next((i for i, r in enumerate(kept) if r["version_id"] == version_id), None) if version_id else len(kept) - 1
    live = live_side(engine, nid) if engine is not None else None
    if version_id and at is None or not (kept or live or queue_row or raw_row):
        return None
    head = (raw_row or {}).get("title") or (kept[-1]["title"] if kept else (queue_row or {}).get("title"))
    notice = live.notice if live else {}
    out = {"notice_id": nid, "title": head, "source_system": (kept[-1] if kept else queue_row or raw_row or {}).get("source_system") or notice.get("source"),
           "detail_url": notice.get("detail_url"), "state": "NONE", "detected_at": None, "version_id": None, "newer": "지금 공고",
           "versions": [{"version_id": r["version_id"], "detected_at": r["detected_at"], "changed": [FIELD_LABELS.get(k, k) for k in r["changed"]]}
                        for r in reversed(kept)],
           "fields": [], "conditions": [], "text": [], "text_compared": False, "impact": [], "as_of": None, "basis": None, "notes": []}
    if kept:
        rec = kept[at]
        old = Side(rec["notice"], rec["source_text"], rec.get("table"))
        nxt = kept[at + 1] if at + 1 < len(kept) else None
        new = Side(nxt["notice"], nxt["source_text"], nxt.get("table")) if nxt else live
        out.update(state="STORED", detected_at=rec["detected_at"], version_id=rec["version_id"], newer="그다음 판" if nxt else "지금 공고")
        out["fields"] = [{"label": FIELD_LABELS.get(f["field"], f["field"]), "old": f["old"], "new": f["new"]} for f in rec["fields"]
                         if not (f["field"] == "eligibility_text" and "source_text" in rec["changed"])]  # 자격 글은 원문 비교에서 보인다
        if new is None:
            out["notes"].append("이 공고는 지금 공고 데이터에 없어 새 판과 비교하지 못합니다. 바뀐 항목만 보입니다.")
            return out
        (a, from_a), (b, from_b) = conditions(old), conditions(new)
        body = "NONE" not in (from_a, from_b) or from_a == from_b
        out.update(conditions=diff_conditions(a, b, body), text=diff_text(old.text, new.text), text_compared=True,
                   basis={"old": BASIS[from_a], "new": BASIS[from_b]}, as_of=engine.reference_date.isoformat())
        if not body:
            side = "새 판" if from_b == "NONE" else "이전 판"
            out["notes"].append(f"{side}은 본문의 자격 조건을 아직 읽지 않아 본문 조건은 비교하지 못합니다. 아래 판정 차이에는 그 영향이 섞여 있을 수 있습니다.")
        elif from_a != from_b:
            out["notes"].append("두 판의 본문 조건을 얻은 방법이 달라, 뜻이 같은 조건도 바뀐 것으로 보일 수 있습니다.")
        try:
            out["impact"] = impact(engine, old, new)
        except Exception as e:  # noqa: BLE001 — 예전 판의 모양이 지금 규칙과 맞지 않아도 원문·조건 비교는 보인다
            log.warning("impact failed: %s %s", nid, type(e).__name__)
            out["notes"].append("이전 판을 지금 규칙으로 다시 판정하지 못했습니다.")
        return out
    if queue_row and queue_row.get("stale_source"):
        reviewed = [_from_gold(c) for c in queue_row.get("gold_conditions") or [] if c.get("condition_type") != "PREFERENCE"]
        b, from_b = conditions(live) if live else ([], "NONE")
        out.update(state="REVIEW_ONLY", conditions=diff_conditions(reviewed, [c for c in b if c["layer"] == "body"], from_b != "NONE"),
                   basis={"old": BASIS["HUMAN"], "new": BASIS[from_b]})
        if live is None:
            out["notes"].append("이 공고는 지금 공고 데이터에 없어 새 판과 비교하지 못합니다.")
        else:
            out.update(text=diff_text(queue_row.get("source_text") or "", live.text), text_compared=True)
        out["notes"].append("검수할 때의 원문과 조건만 남아 있습니다. 접수 기간 같은 다른 항목은 남아 있지 않아 판정은 비교하지 않습니다.")
        return out
    changed = ((raw_row or {}).get("version") or 1) > 1
    out["notes"].append("수집 기록에는 내용이 바뀐 공고로 나오지만, 바뀌기 전 글이 남아 있지 않습니다." if changed else "바뀐 기록이 없는 공고입니다.")
    return out
