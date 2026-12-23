"""검수 큐 자동 분류(2026-12-18 사용자 결정·팀 합의: 사람 검수와 인력 사용을 최대한 줄인다).

검수 큐의 사전 채움 후보(규칙·9B 모델)를 판정에 쓰는 조건만 골라 세 단계로 나눈다.
- GREEN  자동 확인. 9B 후보가 원문 위치가 확실하고, 규칙 후보와 속성·연산자·값이 같고, 근처에 '또는·예외·우대' 같은
         해석이 갈리는 표현이 없고, 정책(`config/auto_review_policy.json`)이 측정으로 켠 종류다. 사람이 보지 않는다
- YELLOW 빠른 확인. 판정에 쓰는 조건인데 GREEN 조건을 다 채우지 못했다(한쪽만 찾음, 정책이 아직 안 켠 종류)
- RED    사람 검수 필수. 원문 위치가 맞지 않거나, 해석이 갈리는 표현이 붙었거나, 두 후보가 충돌한다
         (v2: 위치를 하나로 못 정함·값 해석 불가는 원문이 애매한 게 아니라 YELLOW)
판정에 쓰지 않는 후보(정성 자격·서류·법령 인용 등)는 INFO로 두고 단계 계산에서 뺀다.
INFO도 사람은 봐야 한다: 검수한 50공고 절반에서 사람 정답 193개 중 115개가 INFO 후보에만 있었다(2026-12-23).
같은 공고에서 되풀이된 조건은 하나로 묶는다(mark_repeats, 2026-12-23). 화면이 접어 보일 뿐 단계·자동 반영은 그대로다.

안전장치
- 자동 확인 조건은 `verification_method=AUTO`로 사람 검수와 구분하고, 공고 전체 확인(whole_notice_conditions_complete)을
  절대 켜지 않는다. 판정 엔진은 전체 확인이 없으면 '신청 가능'을 내지 않으므로 자동 확인은 '신청 불가'·'확인 필요' 사유만 좁힌다
- 사람이 손댄 행(검수 완료·작업 중)은 건드리지 않는다
- 종류별 정밀도는 `tools/measure_auto_review.py`가 사람 검수 정답으로 재고, 정책 파일이 그 숫자로 켠다. 무작위 표본 재검수
  (`sample_audit`)로 계속 재며, 기준 아래로 떨어진 종류는 정책에서 끈다
"""
from __future__ import annotations

import json
import math
import random
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "config" / "auto_review_policy.json"

GREEN, YELLOW, RED, INFO = "GREEN", "YELLOW", "RED", "INFO"
AUTO_REVIEWER = "auto-review"
TIER_ORDER = {RED: 0, YELLOW: 1, GREEN: 2}

# 규칙 속성·모델 필드·정답 필드를 같은 묶음으로 본다
FIELD_GROUP = {
    # 규칙 추출기(extract_req) 속성
    "region": "LOCATION", "residence": "ADDRESS", "business_age": "BUSINESS_AGE", "founder_age": "AGE",
    "business_type": "TYPE", "company_size": "TYPE", "certification": "CERTIFICATION", "industry": "INDUSTRY",
    "employee_count": "EMPLOYEE_COUNT", "revenue": "REVENUE",
    # 모델·정답(condition v1.1) 필드
    "BUSINESS_LOCATION": "LOCATION", "APPLICANT_ADDRESS": "ADDRESS", "RESIDENCE": "ADDRESS",
    "BUSINESS_AGE": "BUSINESS_AGE", "REPRESENTATIVE_AGE": "AGE", "APPLICANT_AGE": "AGE",
    "BUSINESS_TYPE": "TYPE", "APPLICANT_TYPE": "TYPE", "CERTIFICATION": "CERTIFICATION", "INDUSTRY": "INDUSTRY",
    "EMPLOYEE_COUNT": "EMPLOYEE_COUNT", "REVENUE": "REVENUE",
}
# 판정 엔진이 실제로 판정하는 묶음(gold_bridge.FIELD_ATTR·evaluator). 나머지는 자동 확인해도 판정이 바뀌지 않는다
EVALUABLE = {"LOCATION", "BUSINESS_AGE", "AGE", "TYPE", "CERTIFICATION", "EMPLOYEE_COUNT"}
# 자동 확인 조건을 판정 입력(정답 필드)으로 옮길 때 쓰는 필드
GOLD_FIELD = {"LOCATION": "BUSINESS_LOCATION", "BUSINESS_AGE": "BUSINESS_AGE", "AGE": "REPRESENTATIVE_AGE",
              "CERTIFICATION": "CERTIFICATION", "EMPLOYEE_COUNT": "EMPLOYEE_COUNT"}
NUMERIC = {"BUSINESS_AGE", "AGE", "EMPLOYEE_COUNT", "REVENUE"}
NUM_RANGE = {"BUSINESS_AGE": (0, 100), "AGE": (0, 120), "EMPLOYEE_COUNT": (0, 1_000_000)}
OPS = {"LT", "LTE", "GT", "GTE", "EQ", "IN"}

# 해석이 갈리는 표현: 묶음 논리(또는), 예외·단서, 우대·가점(필수 아님), 예정·준비
RISK = re.compile(r"또는|이거나|혹은|중\s*하나|어느\s*하나|하나\s*이상|\bor\b|및/또는|"
                  r"단[,\s]|다만|예외|제외하고|제외한|불구하고|"
                  r"우대|가점|우선|권장|선호|"
                  r"예정|준비\s*중|가능|이전할|이전\s*예정|"
                  r"등\s*[)\]]|외\s*\d|\*", re.IGNORECASE)
# v2(2026-12-18 오후, 운영 큐 RED 사유 점검): 오탐을 줄인다
# - '우선지원대상기업'은 고용보험 용어라 우선 선정(우대)이 아니다
# - '희망'은 지역 조건에서만 위험하다('도내 창업을 희망하는' = 아직 그 지역에 없음). 유형·나이·업력에는 목적 표현이다
# - 각주 표시(*)는 각주 줄을 따라가 그 내용으로 판단한다. 후보 줄이 각주 자체면 지금처럼 RED
RISK_TERMS = re.compile(r"우선\s*지원\s*대상")
LOCATION_RISK = re.compile(r"희망")
FOOT_MARK = re.compile(r"\^?\(\\?\*[^)]*\)|\\?\*+")
FOOT_LINE = re.compile(r"^\s*[-#>|\s]*\\?\*")
# 묶음 후보(IN) 근거 안의 '또는'은 값 목록으로 이미 잡혔다(예: '서울 또는 경기 소재' → IN[서울, 경기])
OR_IN_SPAN = re.compile(r"및/또는|또는|이거나|혹은|\bor\b", re.IGNORECASE)
# 지역 조건인데 시·도보다 좁은 구역(밀집지역·산업단지·특구 등)을 가리키면 시·도 이름만으로 판정하면 안 된다(측정 2026-12-18, 울산 밀집지역)
NARROW_AREA = re.compile(r"밀집|단지|특구|지구|구역|권역|클러스터|입주|센터\s*내|캠퍼스")
# 묶음 논리 표현. 자격 구역 어디에든 있으면 자동 확인 조건 하나로 '신청 불가'를 내지 않는다(다른 줄이 대안일 수 있다)
OR_WORDS = re.compile(r"또는|이거나|혹은|중\s*(?:하나|어느|1개|한\s*가지)|어느\s*하나|하나\s*이상|\bor\b|택\s*1|①.*②", re.IGNORECASE | re.DOTALL)
# 2026-12-23 사람 검수 50건에서 나온 오류 둘: 재무 기준의 예외 목록('다만 아래의 어느 하나는 예외 … ① 창업 3년 미만')을 업력 자격으로,
# 지원금을 받아 채용할 근로자의 나이('구직등록 … 만 35세 이상의 사람')를 신청자 나이로 읽었다
LIST_ITEM = re.compile(r"\s*(?:[①-⑳]|\(?\d{1,2}[.)]|[가-하][.)])\s*")
EXCEPTION_INTRO = re.compile(r"예외|다만|제외하지|불구하고")
EMPLOYEE_CONTEXT = re.compile(r"구직\s*등록|구직자|실업|피보험자|채용한|채용할|고용한|신규\s*채용|근로자")
# 우대·가점 항목 머리(예: '□ 공통 우대사항')
PREF_HEADER = re.compile(r"우대|가점|가산|선정\s*시|평가\s*(?:기준|항목)|우선\s*(?:선정|지원)")
HEADER_LINE = re.compile(r"^\s*(?:[-#*>|\s]*)(?:[□■○●◦❍▶▷◆◇※<\[【]|\d+[.)]|[가-하][.)]|[IVX]+\.)")
# 기업 유형이 여러 개 나열됨(괄호 밖의 및·쉼표·와/과). 신청자 묶음이 대안일 수 있다(측정 2026-12-18 KSTARTUP:176129)
TYPE_LIST = re.compile(r"\s및\s|,|、|ㆍ|·|[가-힣](?:와|과)\s")
_PAREN = re.compile(r"\([^)]*\)|（[^）]*）|\[[^\]]*\]")
_NORM = re.compile(r"[\s「」｢｣『』()（）\[\]·ㆍ・,.\-]")


# ---------- 정규화 ----------
def group(c: dict) -> str | None:
    return FIELD_GROUP.get(str(c.get("attribute") or c.get("field") or ""))


def _region(name: str) -> str | None:
    try:
        from tools.graphrag.label_eval import resolve_region
    except Exception:  # noqa: BLE001
        return None
    rid, ambiguous = resolve_region(name)
    return rid if rid and not ambiguous else None


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and math.isfinite(v):
        return float(v)
    if isinstance(v, str) and re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", v):
        return float(v)
    return None


def raw_values(c: dict) -> list:
    """후보 값 → 값 목록(규칙 dict, 모델 문자열·목록·숫자 모두)."""
    v = c.get("value")
    if isinstance(v, dict):
        if "labels" in v and isinstance(v["labels"], list):
            return list(v["labels"])
        if "concepts" in v and isinstance(v["concepts"], list) and not v.get("labels"):
            return list(v["concepts"])
        for k in ("name", "label", "value"):
            if v.get(k) is not None:
                return [v[k]]
        return []
    if isinstance(v, list):
        return list(v)
    return [] if v is None else [v]


def canon_values(c: dict) -> tuple | None:
    """비교용 값(정렬한 튜플). 해석할 수 없으면 None."""
    g = group(c)
    vals = raw_values(c)
    if not vals:
        return None
    if g in NUMERIC:
        nums = [_num(x) for x in vals]
        if len(nums) != 1 or nums[0] is None:
            return None
        lo, hi = NUM_RANGE.get(g, (0, float("inf")))
        return (nums[0],) if lo <= nums[0] <= hi else None
    out = []
    for x in vals:
        if not isinstance(x, str) or not x.strip():
            return None
        s = x.strip()
        if g in ("LOCATION", "ADDRESS"):
            rid = s if s.startswith("REGION:") else _region(s)
            if rid is None:
                return None
            out.append(rid)
        else:
            out.append(_NORM.sub("", s).replace("(예비)", "예비"))
    return tuple(sorted(set(out)))


def canon_op(c: dict) -> str | None:
    op = c.get("operator")
    if op in ("IS_A", "EXISTS", "WITHIN", "EQ", "IN"):  # 값 하나짜리 IN과 EQ는 같은 조건이다
        vals = canon_values(c)
        return None if vals is None else ("EQ" if len(vals) == 1 else "IN")
    return op if op in OPS else None


def span(c: dict) -> tuple[int, int] | None:
    for key in ("condition_reference", "evidence_reference"):
        ref = c.get(key) or {}
        s, e = ref.get("start_char"), ref.get("end_char")
        if isinstance(s, int) and isinstance(e, int) and 0 <= s < e:
            return s, e
    return None


def overlaps(a: tuple[int, int] | None, b: tuple[int, int] | None) -> bool:
    return bool(a and b and a[0] < b[1] and b[0] < a[1])


def part_of(small: dict, big: dict) -> bool:
    """small의 값이 9B 묶음 후보 big(IN)의 값 안에 다 들어간다(예: 규칙 '서울' ⊂ 9B IN[서울, 경기])."""
    if big.get("extraction_method") != "llm" or canon_op(big) != "IN" or small is big:
        return False
    if group(small) != group(big) or small.get("condition_type") != big.get("condition_type"):
        return False
    vs, vb = canon_values(small), canon_values(big)
    return bool(vs and vb) and set(vs) <= set(vb) and canon_op(small) in ("EQ", "IN")


def same_condition(a: dict, b: dict) -> bool:
    """속성 묶음·연산자·값이 같다(근거 위치는 따로 본다)."""
    ga, gb = group(a), group(b)
    if not ga or ga != gb:
        return False
    va, vb = canon_values(a), canon_values(b)
    return va is not None and va == vb and canon_op(a) == canon_op(b)


def footnotes_after(text: str, hi: int, max_lines: int = 8) -> list[str]:
    """후보 줄 아래 가까운 각주 줄(별표로 시작)."""
    out, pos = [], hi
    for _ in range(max_lines):
        if pos < 0 or pos >= len(text):
            break
        nxt = text.find("\n", pos + 1)
        line = text[pos + 1: len(text) if nxt < 0 else nxt]
        if FOOT_LINE.match(line):
            out.append(line)
        pos = nxt
    return out


def mask_or_in_span(line: str, lo: int, sp: tuple[int, int]) -> str:
    """줄에서 후보 근거 안의 '또는' 류만 지운다(위치는 그대로)."""
    a, b = max(sp[0] - lo, 0), min(sp[1] - lo, len(line))
    if a >= b:
        return line
    return line[:a] + OR_IN_SPAN.sub(lambda m: " " * len(m.group(0)), line[a:b]) + line[b:]


def risk_text(c: dict, text: str, line: str, lo: int, sp: tuple[int, int], cands: list[dict] = ()) -> str:
    """위험 표현을 찾을 글: 후보 줄(+각주). 용어와, 같은 줄 9B 묶음 후보(IN) 근거 안의 '또는'은 뺀다."""
    for o in [c, *cands]:
        osp = span(o)
        if (o is c or o.get("extraction_method") == "llm") and osp and canon_op(o) == "IN" and lo <= osp[0] < lo + len(line):
            line = mask_or_in_span(line, lo, osp)
    if FOOT_LINE.match(line):  # 후보가 각주 줄에 있으면 별표가 위험 표현으로 남는다
        body = line
    elif FOOT_MARK.search(line):
        notes = [FOOT_MARK.sub(" ", x) for x in footnotes_after(text, lo + len(line))]
        body = FOOT_MARK.sub(" ", line) + "\n" + "\n".join(notes)
    else:
        body = line
    return RISK_TERMS.sub(" ", body)


def header_of(text: str, s: int, max_lines: int = 8) -> str:
    """후보 줄 위쪽에서 가장 가까운 항목 머리 줄(빈 줄을 만나면 멈춘다). 없으면 ''."""
    pos = text.rfind("\n", 0, s)
    for _ in range(max_lines):
        if pos < 0:
            return ""
        prev = text.rfind("\n", 0, pos)
        line = text[prev + 1:pos]
        if not line.strip():
            return ""
        if HEADER_LINE.match(line):
            return line
        pos = prev
    return ""


def list_intro(text: str, s: int, max_lines: int = 12) -> str:
    """후보가 번호 목록(①, 1., 가.)의 한 항목이면 그 목록을 여는 문장. 목록이 아니거나 못 찾으면 ''."""
    pos = text.rfind("\n", 0, s)
    if pos < 0 or not LIST_ITEM.match(text[pos + 1:]):
        return ""
    for _ in range(max_lines):
        if pos < 0:
            return ""
        prev = text.rfind("\n", 0, pos)
        line = text[prev + 1:pos]
        if line.strip() and not LIST_ITEM.match(line):
            return line
        pos = prev
    return ""


def line_of(text: str, s: int, e: int) -> str:
    lo = text.rfind("\n", 0, s) + 1
    hi = text.find("\n", e)
    return text[lo: len(text) if hi < 0 else hi]


# ---------- 정책 ----------
def load_policy(path: Path = POLICY_PATH) -> dict:
    if not path.exists():
        return {"version": "none", "green_groups": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def class_key(c: dict, agree: bool) -> str:
    return f"{group(c)}|{'agree' if agree else 'single'}"


# ---------- 분류 ----------
def classify(c: dict, text: str, cands: list[dict], policy: dict) -> dict:
    """후보 하나의 단계와 사유."""
    g = group(c)
    if c.get("condition_type") not in ("ELIGIBILITY", "EXCLUSION") or g not in EVALUABLE:
        return {"tier": INFO, "reasons": ["판정에 쓰지 않는 조건"]}
    sp = span(c)
    if c.get("extraction_method") == "llm" and not c.get("anchored"):
        # v2: 원문이 애매한 게 아니라 기계가 못 맞춘 것이라 빠른 확인(사람이 위치를 찍는다)
        return {"tier": YELLOW, "reasons": ["근거 위치가 원문에서 하나로 정해지지 않음"]}
    if sp is None or (c.get("extraction_method") == "llm" and text[sp[0]:sp[1]] != c.get("raw_text")):
        return {"tier": RED, "reasons": ["근거 위치가 원문과 맞지 않음"]}
    if canon_values(c) is None or canon_op(c) is None:
        return {"tier": YELLOW, "reasons": ["값·연산자를 해석할 수 없음(사람이 값을 넣는다)"]}
    others = [o for o in cands if o is not c and group(o) == g and overlaps(span(o), sp)]
    if c.get("extraction_method") != "llm" and any(part_of(c, o) for o in others):
        # 9B 묶음 후보(IN)의 일부. 판단은 9B 후보가 한다(행 단계에 세지 않는다)
        return {"tier": YELLOW, "reasons": ["9B 묶음 후보의 일부"], "class": f"{g}|part", "agree": True, "carrier": False}
    if any(not same_condition(c, o) and not part_of(o, c) and canon_values(o) is not None
           and o.get("condition_type") == c.get("condition_type") for o in others):
        return {"tier": RED, "reasons": ["같은 근거의 다른 후보와 값이 다름"]}
    line = line_of(text, *sp)
    lo = text.rfind("\n", 0, sp[0]) + 1
    hi = lo + len(line)
    # 같은 줄에 같은 종류·다른 값의 조건이 또 있으면(예: '창업 7년 이내, 신산업 분야는 10년 이내') 조건이 갈린다
    # (측정 2026-12-18, 동료 검수 PR #403의 KSTARTUP:179850)
    same_line = [o for o in cands if o is not c and group(o) == g and span(o) and lo <= span(o)[0] < hi
                 and o.get("condition_type") == c.get("condition_type") and canon_values(o) is not None and not same_condition(c, o)
                 and not part_of(o, c)]
    if same_line:
        return {"tier": RED, "reasons": ["같은 줄에 기준이 다른 같은 종류 조건(분야별 기준 등)"]}
    if RISK.search(risk_text(c, text, line, lo, sp, cands)):
        return {"tier": RED, "reasons": ["또는·예외·우대 등 해석이 갈리는 표현"]}
    if EXCEPTION_INTRO.search(list_intro(text, sp[0])):
        return {"tier": RED, "reasons": ["예외를 나열한 목록의 항목(자격 조건이 아님)"]}
    if g == "AGE" and EMPLOYEE_CONTEXT.search(text[max(0, sp[0] - 200): hi]):
        return {"tier": RED, "reasons": ["채용할 근로자의 나이일 수 있음(신청자 나이인지 불확실)"]}
    if PREF_HEADER.search(header_of(text, sp[0])):
        return {"tier": RED, "reasons": ["우대·가점 항목 아래의 조건(필수인지 불확실)"]}
    if g in ("LOCATION", "ADDRESS") and LOCATION_RISK.search(line):
        return {"tier": RED, "reasons": ["또는·예외·우대 등 해석이 갈리는 표현(지역 '희망')"]}
    # 묶음 후보(IN)는 자기 근거 안의 나열을 값으로 잡았다. 근거 밖에 또 나열이 있으면 RED
    list_line = line if canon_op(c) != "IN" else line[:max(sp[0] - lo, 0)] + line[min(sp[1] - lo, len(line)):]
    if g == "TYPE" and TYPE_LIST.search(_PAREN.sub("", list_line)):
        return {"tier": RED, "reasons": ["유형이 여러 개 나열됨(및·쉼표, 대안일 수 있음)"]}
    if g in ("LOCATION", "ADDRESS") and NARROW_AREA.search(line):
        return {"tier": RED, "reasons": ["시·도보다 좁은 구역(밀집지역·단지 등)"]}
    method = c.get("extraction_method")
    agree = any(o.get("extraction_method") not in (None, method) and same_condition(c, o) for o in others)
    multi = canon_op(c) == "IN"
    if method == "llm" and multi and not agree:
        # 규칙이 값을 하나씩 따로 찾은 경우: 겹치는 규칙 후보 값의 합이 9B 값 목록과 같으면 일치로 본다
        parts = [o for o in others if o.get("extraction_method") != "llm" and part_of(o, c)]
        agree = len(parts) >= 2 and set().union(*(set(canon_values(o)) for o in parts)) == set(canon_values(c))
    key = class_key(c, agree) + ("_in" if multi and agree else "")
    if method != "llm":  # 규칙 후보는 9B 후보와 짝일 때 9B 쪽으로 판정에 들어간다
        return {"tier": YELLOW if not agree else GREEN, "reasons": ["규칙 후보"], "class": key, "agree": agree,
                "carrier": False}
    if not agree:
        return {"tier": YELLOW, "reasons": ["규칙 후보와 일치하지 않음(한쪽만 찾음)"], "class": key, "agree": False}
    if key not in (policy.get("green_groups") or {}):
        return {"tier": YELLOW, "reasons": [f"정책이 아직 자동 확인을 켜지 않은 종류({key})"], "class": key, "agree": True}
    return {"tier": GREEN, "reasons": ["9B·규칙 일치, 위치 확실, 해석이 갈리는 표현 없음"], "class": key, "agree": True,
            "carrier": True}


def _repeat_key(c: dict) -> tuple | None:
    """같은 조건인지 가르는 열쇠. 판정에 쓰는 조건은 값으로, 나머지는 문구로 본다. 알 수 없으면 None."""
    kind = c.get("condition_type")
    if c["auto_review"]["tier"] == INFO:
        text = re.sub(r"<br\s*/?>|[\W_]", "", c.get("raw_text") or "")
        return (INFO, kind, text) if text else None
    op, vals = canon_op(c), canon_values(c)
    return None if op is None or vals is None else (group(c), kind, op, vals)


def covered(c: dict, others: list[dict], ratio: float = 0.8) -> bool:
    """c의 근거 글자 가운데 ratio 이상을 종류가 같은 others가 함께 덮는다."""
    sp = span(c)
    if sp is None:
        return False
    hit: set[int] = set()
    for o in others:
        osp = span(o)
        if osp and o.get("condition_type") == c.get("condition_type"):
            hit.update(range(max(sp[0], osp[0]), min(sp[1], osp[1])))
    return len(hit) >= ratio * (sp[1] - sp[0])


def mark_repeats(shown: list[dict]) -> dict:
    """사람이 볼 후보 가운데 같은 조건을 하나로 묶고, 묶은 뒤의 수를 돌려준다.

    가장 앞에 나온 후보를 대표로 남기고 나머지에 fold="repeat"을 적는다. 값을 해석하지 못한 후보는 같은지 알 수 없어 묶지 않는다.
    같은 값도 위치에 따라 뜻이 다를 수 있어 지우지 않는다. 묶음의 단계는 그중 가장 엄한 것으로 센다."""
    order = {**TIER_ORDER, INFO: 3}
    groups: dict[tuple, list[dict]] = {}
    for i, c in enumerate(shown):
        groups.setdefault(_repeat_key(c) or (i,), []).append(c)
    todo = {RED: 0, YELLOW: 0, INFO: 0}
    for members in groups.values():
        members.sort(key=lambda c: (span(c) or (math.inf, 0))[0])
        head, rest = members[0], members[1:]
        for c in rest:
            c["auto_review"].update(fold="repeat", repeat_of=head.get("candidate_id"))
        todo[min((c["auto_review"]["tier"] for c in members), key=order.__getitem__)] += 1
    return {**todo, "total": sum(todo.values()), "repeats": len(shown) - sum(todo.values())}


def triage_row(row: dict, policy: dict | None = None) -> dict:
    """행의 후보에 auto_review를 붙이고 행 요약을 돌려준다(행을 바꾼다)."""
    policy = load_policy() if policy is None else policy
    text = row.get("source_text") or ""
    cands = row.get("prefill_candidates") or []
    counts = {GREEN: 0, YELLOW: 0, RED: 0, INFO: 0}
    shown: list[dict] = []
    llm = [c for c in cands if c.get("extraction_method") == "llm"]
    for c in cands:
        res = classify(c, text, cands, policy)
        c["auto_review"] = {**res, "policy": policy.get("version")}
        if c.get("extraction_method") == "llm" or res["tier"] in (RED, INFO):
            counts[res["tier"]] += 1
            if res["tier"] == INFO and c.get("extraction_method") != "llm" and covered(c, llm):
                c["auto_review"]["fold"] = "paired"  # 규칙이 줄째로 잡은 글을 9B 후보가 나눠 담았다
            elif res["tier"] != GREEN:
                shown.append(c)
        elif res["tier"] == YELLOW and not any(  # 규칙만 찾은 판정 조건은 사람이 볼 몫
                o.get("extraction_method") == "llm" and overlaps(span(o), span(c)) and group(o) == group(c) for o in cands):
            counts[YELLOW] += 1
            shown.append(c)
        else:  # 같은 자리의 9B 후보로 본다
            c["auto_review"]["fold"] = "paired"
    todo = mark_repeats(shown)
    tier = RED if counts[RED] else YELLOW if counts[YELLOW] else GREEN if counts[GREEN] else None
    summary = {"tier": tier, "counts": counts, "policy": policy.get("version"), "human_needed": tier in (RED, YELLOW),
               "todo": todo}
    row["auto_review"] = summary
    return summary


def auto_conditions(row: dict) -> list[dict]:
    """GREEN 9B 후보 → 판정 입력 조건(정답 v1.1 모양, verification_method=AUTO). triage_row 뒤에 부른다."""
    from tools.requirement_review_queue import make_id
    text = row.get("source_text") or ""
    out, seen = [], set()
    for c in row.get("prefill_candidates") or []:
        ar = c.get("auto_review") or {}
        if c.get("extraction_method") != "llm" or ar.get("tier") != GREEN:
            continue
        g = group(c)
        s, e = span(c)
        field = GOLD_FIELD.get(g)
        if g == "TYPE":
            field = "APPLICANT_TYPE" if c.get("attribute") == "APPLICANT_TYPE" else "BUSINESS_TYPE"
        vals = raw_values(c)
        op = canon_op(c)
        if g in NUMERIC:
            value, unit = canon_values(c)[0], "PERSON" if g == "EMPLOYEE_COUNT" else "YEAR"
            value = int(value) if float(value).is_integer() else value
        else:
            value, unit = (vals[0] if op == "EQ" else vals), None
        cid = make_id(row["notice_id"], c["condition_type"], s, e, text[s:e])
        if cid in seen:
            continue
        seen.add(cid)
        out.append({"gold_condition_id": cid, "condition_type": c["condition_type"], "field": field, "category": field,
                    "operator": op, "value": value, "unit": unit, "raw_text": text[s:e],
                    "source_field": row.get("source_field"), "evidence_reference": {"start_char": s, "end_char": e},
                    "reference_date_type": "UNKNOWN", "review_status": "VERIFIED", "verification_method": "AUTO",
                    "auto_policy": ar.get("policy"), "auto_class": ar.get("class"),
                    "review_comment": "자동 확인(9B·규칙 일치)"})
    return out


def masked_source(row: dict) -> str:
    """GREEN 묶음 후보(IN) 근거 안의 '또는'을 지운 원문(위치 그대로). 그 '또는'은 값 목록으로 잡혔다."""
    text = row.get("source_text") or ""
    for c in row.get("prefill_candidates") or []:
        if c.get("extraction_method") == "llm" and (c.get("auto_review") or {}).get("tier") == GREEN and canon_op(c) == "IN":
            s, e = span(c)
            text = text[:s] + OR_IN_SPAN.sub(lambda m: " " * len(m.group(0)), text[s:e]) + text[e:]
    return text


def eligibility_text(row: dict, text: str | None = None) -> str:
    text = (row.get("source_text") or "") if text is None else text
    segs = [s for s in row.get("segments") or [] if s.get("condition_type") == "ELIGIBILITY"]
    return "\n".join(text[s["start"]:s["end"]] for s in segs) if segs else text


def auto_row(row: dict) -> dict | None:
    """사람이 손대지 않은 행 → 자동 확인 검수 행(ingest 입력). 아래를 모두 만족할 때만 만든다. 아니면 None.

    - 행 단계가 GREEN: 판정에 쓰는 후보가 모두 GREEN(빨강·노랑이 하나라도 있으면 그 조건과 묶음 관계를 사람이 봐야 한다)
    - 자격 구역에 '또는·중 하나' 같은 묶음 논리 표현이 없다(자동 조건 하나가 사실은 여러 대안 중 하나일 수 있다)
    공고 전체 확인은 켜지 않는다(판정 엔진이 '신청 가능'을 내지 않게). 조건 사이 논리는 정하지 않는다(2개 이상이면 엔진이
    UNRESOLVED로 두어 판정하지 않고, 1개일 때만 그 조건이 '신청 불가' 사유가 될 수 있다)."""
    summary = row.get("auto_review") or {}
    if summary.get("tier") != GREEN or OR_WORDS.search(eligibility_text(row, masked_source(row))):
        return None
    conds = auto_conditions(row)
    if not conds:
        return None
    from datetime import datetime, timezone
    return {**row, "gold_conditions": conds, "missed_condition_candidates": [], "gold_logic_roots": [],
            "whole_notice_conditions_complete": False, "review_status": "VERIFIED", "adjudication_status": "REVIEWED_COMPLETE",
            "reviewer": AUTO_REVIEWER, "verification_method": "AUTO",
            "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "review_comment": f"자동 확인 {len(conds)}건({(row.get('auto_review') or {}).get('policy')})"}


INGEST_KEYS = ("notice_id", "source_field", "source_text", "source_system", "detail_url", "title", "gold_conditions", "gold_logic_roots",
               "missed_condition_candidates", "reviewer", "reviewed_at", "adjudication_status", "whole_notice_conditions_complete",
               "source_hash", "review_comment", "verification_method")


def write_auto(rows: list[dict], out_dir: Path, policy: dict | None = None) -> dict:
    """사람이 손대지 않은 행에서 자동 확인 행을 만들어 `out_dir/auto_condition_gold.jsonl`에 쓴다(판정 엔진이 사람 검수 다음으로 읽는다).

    ingest와 같은 검사(check_row)를 통과한 행만 쓴다. 정책이 꺼져 있으면(enabled=false) 빈 파일을 쓴다."""
    from tools.requirement_review_queue import check_row, touched, write_jsonl
    policy = load_policy() if policy is None else policy
    tiers: dict[str, int] = {}
    out, rejected = [], []
    for r in rows:
        if touched(r) or r.get("stale_source"):
            continue
        summary = r.get("auto_review") or triage_row(r, policy)
        tiers[str(summary.get("tier"))] = tiers.get(str(summary.get("tier")), 0) + 1
        if policy.get("enabled") is False:
            continue
        a = auto_row(r)
        if a is None:
            continue
        errs = check_row(a)
        if errs:
            rejected.append({"notice_id": r["notice_id"], "errors": errs[:3]})
            continue
        out.append({k: a.get(k) for k in INGEST_KEYS})
    write_jsonl(out_dir / "auto_condition_gold.jsonl", out)
    report = {"policy": policy.get("version"), "enabled": policy.get("enabled") is not False, "untouched_rows": sum(tiers.values()),
              "row_tiers": tiers, "auto_rows": len(out), "auto_conditions": sum(len(x["gold_conditions"]) for x in out),
              "human_needed": tiers.get(RED, 0) + tiers.get(YELLOW, 0), "rejected": rejected[:20], "rejected_count": len(rejected)}
    (out_dir / "auto_review_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


# ---------- 정밀도 ----------
def wilson_lower(k: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = k / n
    d = 1 + z * z / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / d


def sample_audit(rows: list[dict], k: int = 20, seed: int | None = None) -> list[dict]:
    """자동 확인 조건 무작위 표본(사람 재검수용). 종류마다 고르게 뽑는다."""
    rng = random.Random(seed)
    pool: dict[str, list[dict]] = {}
    for r in rows:
        for c in r.get("gold_conditions") or []:
            if c.get("verification_method") == "AUTO":
                pool.setdefault(c.get("auto_class") or "?", []).append({"notice_id": r["notice_id"], **c})
    out: list[dict] = []
    keys = sorted(pool)
    while len(out) < k and any(pool.values()):
        for key in keys:
            if pool[key] and len(out) < k:
                out.append(pool[key].pop(rng.randrange(len(pool[key]))))
    return out


def main(argv: list[str] | None = None) -> int:
    """apply: 검수 큐 파일로 자동 확인 행을 다시 만든다 / audit: 자동 확인 조건 무작위 표본(사람 재검수용)."""
    import argparse
    import sys

    from tools.requirement_review_queue import QUEUE, SERVICE_SPLIT, read_jsonl, write_jsonl
    ap = argparse.ArgumentParser(description=main.__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("apply")
    p.add_argument("--queue", type=Path, default=QUEUE)
    p = sub.add_parser("audit")
    p.add_argument("--queue", type=Path, default=QUEUE)
    p.add_argument("-k", type=int, default=20)
    p.add_argument("--seed", type=int)
    p.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    out_dir = a.queue.parent / SERVICE_SPLIT
    if a.cmd == "apply":
        rep = write_auto(read_jsonl(a.queue), out_dir)
        print(json.dumps({k: v for k, v in rep.items() if k != "rejected"}, ensure_ascii=False, indent=1))
        return 0
    sample = sample_audit(read_jsonl(out_dir / "auto_condition_gold.jsonl"), a.k, a.seed)
    if a.out:
        write_jsonl(a.out, sample)
    for s in sample:
        print(json.dumps({k: s.get(k) for k in ("notice_id", "auto_class", "field", "operator", "value", "raw_text")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
