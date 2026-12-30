"""사람 검수 없이 신청자 한 명을 네 구분으로 판정한다. 모델을 부르지 않고 이미 읽어 둔 초안 세 벌을 쓴다. 로컬 실험, 운영에서 부르지 않는다.

- 미충족: 세 초안이 모두 필수로 읽고 원문 대조를 거친 조건(`auto_close_vote.close_row`)에 어긋날 때만.
- 기본 조건 충족: 초안마다 그 논리대로 판정해 둘 이상이 통과하고, 미충족이라는 초안이 하나도 없을 때.
- 조건 충족: 기본 조건 충족이면서, 세 초안 모두 직접 확인할 개별 조건을 하나도 남기지 않을 때(사용자 결정 2026-12-24).
- 확인 필요: 나머지.
입력으로 받지 않는 조건, 신청자가 말하지 않은 제외 조건, '중소기업 예정'은 판정을 막지 않고 안내만 한다(사용자 결정 2026-12-23·24).
희망·의향·계획·예정처럼 앞으로의 일을 적은 조건은 '조건 충족'도 막지 않는다(사용자 결정 2026-12-24).
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache

from tools import auto_close as ac
from tools import auto_close_vote as av
from tools import auto_regions
from tools import auto_review as ar
from tools.graphrag import evaluator as ev
from tools.graphrag import gold_bridge, label_eval
from tools.measure_auto_close import engine_input

BAD, OK, BASIC, ASK = "미충족", "충족", "기본충족", "확인필요"
GUIDE = "안내"  # 판정을 막지 않고 신청자에게 알려만 주는 조건
TYPES = ev.BUSINESS_TYPE_CHOICES | ev.SME_FAMILY
NATIONWIDE = {"국내", "대한민국", "전국", "한국", "국내외"}
ANYWHERE = re.compile(r"국내|대한민국|전국|한국|제한\s*(?:이\s*)?없")
SIZE = re.compile("소상공인|소기업|중소기업|중견기업|대기업|중소(?=[·ㆍ・,/및 ]{1,4}중견)")
OUT = re.compile(r"제외|아닌|불가|이외|^\s*외")
PLACE = re.compile(r"([가-힣]{2,}?(?:특별자치시|특별자치도|특별시|광역시|시|군|구|도))"
                   # 뒤에 바로 붙는 말: '경주시인 자', '철원군민이고', '경주시<br>'도 지역이다. '경기도민 우대'는 갖춰야 하는 조건이 아니다(2026-12-30)
                   r"(?=에|의|내|관내|소재|로|를|\s|$|,|·|\)|\(|<|/|['’\"”]|이(?:고|며|면|거나|어야)|(?:인|민)(?!.{0,8}우대))")
CAPITAL = {"REGION:1100000000", "REGION:2800000000", "REGION:4100000000"}
ADDRESS = {"region", "applicant_address", "address", "residence"}
BLOCKED = {"REVIEW_STALE", "SCOPE_VARIES", "GOLD_REQUIREMENTS_EMPTY", "GOLD_LOGIC_INVALID"}
# ---- 신청 자격을 묻지 않는 문구 ----
PAPERS = re.compile(r"제출|신청서|사본|동의서|증명|확인서|서식|증빙|첨부|등본")
# '연구소 인정서', '공장등록증', '협의가 된'은 서류 이름이 아니라 갖춰야 할 조건을 뜻한다. 사업자등록증은 누구나 낸다
PAPERS_NEED = re.compile(r"완료|보유|이행|이수|협의|승인|동일|체결|인정서|인증|허가|면허|면장|특허|구매확인서|연구소|(?<!사업자)등록증|통신판매")
AFTER = re.compile(r"선정\s*(?:된\s*)?(?:이후|후|시(?![가-힣]*군))|선정(?:된)?\s*기업은|약정\s*체결\s*후|지원금\s*지급")
ALLOWS = re.compile(r"(?:경우|기업|업체|사업장|스타트업)(?:에도|도)\s*(?:[가-힣]+\s*)?(?:신청|지원|참여)\s*가능(?:함|하다|합니다)?[\s.)]*$|소급\s*(?:신청|지원)\s*가능(?:함)?[\s.)]*$")  # '가능하나, …'처럼 말이 이어지면 조건이 더 있다
REGARDLESS = re.compile(r"(?:관계|상관)\s*없이\s*(?:[가-힣]+\s*)?(?:신청|지원|참여)(?:이)?\s*가능(?:함|하다|합니다)?[\s.)]*$")
QUOTA = re.compile(r"(?:동일|다수|업체당|업체별|기업당|기업별|개사당|1개\s*(?:업체|기업)당).{0,40}?(?:만\s*(?:신청|지원)|한하여\s*지원|까지\s*(?:신청|지원))")
# ---- 희망·의향·계획·예정(사용자 결정 2026-12-24: 앞으로의 일은 조건에 반영하지 않는다) ----
WISH = r"(?:희망|의향|의지|계획|관심|수요|예정|준비)(?:이|가|을|를)?\s*(?:하는|하고\s*있는|한|있는|중인|인)?|(?:하고자|하려고)\s*하는|하려는|원하는|필요(?:한|로\s*하는)"
FUTURE = re.compile(rf"\(?(?:{WISH})\)?\s*(?:(?:국내|전국|모든|초기|예비|중소기업|중소|중견|스타트업|및|[·ㆍ,])\s*)*(?:기업|스타트업|업체|사업자|소상공인|농업인|자|곳)?\s*(?:등)?[\s.)]*$")
# 지금 갖춰야 할 것이 함께 적혀 있으면 앞으로의 일만 적은 문구가 아니다
NOW = re.compile(r"보유|실적|등록|이력|완료(?!할)|체결된|담보|보증|거주|재직|소재|특허|제조|수출업체|(?<!20)\d\s*(?:점|억|만|명|인|%)|이상|이하|미만")
# 앞부분에 이미 있었던 일이나 지금 상태가 적혀 있으면('…을 지원받은 소상공인 중 수출 예정인') 그 조건은 남는다
FACT = re.compile(r"받은|[했었였]던|이직|폐업|휴업|졸업|수료|입주|가입|선정된|거주|재직|소재|위치|(?:본사|공장|사업장|주소|본점|지점)[^,]*(?:둔|있는)|(?:인|업|자|체)\s*중\s")
FOUNDING = re.compile(r"창업(?:을|\s)*(?:희망|예정|준비|하고자|하려|계획)")  # '창업을 희망하는 자'는 예비창업자라는 뜻이다
# ---- 이미 확인한 조건을 되풀이한 문구 ----
SIZE_LAW = re.compile(r"[「｢\"“][^」｣\"”]*(?:중소기업|소상공인|중견기업)[^」｣\"”]*[」｣\"”]|(?:중소기업|소상공인)\s*기본법")
CLAUSE = re.compile(r"(?:동법\s*)?(?:시행령\s*)?제\s*\d+\s*[조항호](?:의\s*\d+)?|동법|시행령|에\s*(?:의한|따른|의거한|해당하는|정한)|규정|상의?(?=\s)")
STAFF = re.compile(r"(?:상시\s*)?근로자\s*(?:수)?(?:가|이)?\s*\d+\s*[인명]\s*(?:미만|이하|이상)(?:인|의)?")
YEARS = re.compile(r"(?:창업|업력|설립)\s*(?:후\s*)?\d+\s*년\s*(?:이내|이하|미만|이상)(?:인|의)?")
SIZES = {"중소기업", "중소", "소상공인", "소기업", "중견기업", "중견", "대기업"}
AUDIENCE = {"근로자", "정규직 근로자", "구직자"}  # 기업이 아니라 함께 혜택을 받는 사람만 적은 문구
FULL_SIZES_BY_WORD = {"중소기업": "중소기업", "중소": "중소기업", "소상공인": "소상공인", "소기업": "소기업", "중견기업": "중견기업", "중견": "중견기업", "대기업": "대기업"}
FULL_SIZES = set(FULL_SIZES_BY_WORD.values())
SIZE_WORD = re.compile("중소기업|중소|소상공인|소기업|중견기업|중견|대기업")
SIZE_LIST = re.compile(rf"(?:{SIZE_WORD.pattern})(?:\s*(?:[,·⋅・ㆍ/]|및|또는|이나|나)\s*(?:초기\s*)?(?:{SIZE_WORD.pattern}))+")
FIRMS = {"기업", "업체", "사업장", "사업주", "사업자", "회사", "기업체"}
BODIES = {"대학", "연구기관", "연구소", "의료기관", "기관", "단체", "공공기관", "공기업", "지방공기업", "비영리단체", "비영리민간단체", "비영리법인"}  # 기업과 나란히 적힌 다른 신청 주체
FILLER = {"국내", "전국", "모든", "소재", "소재한", "소재하는", "관내", "도내", "본사", "공장", "사업장이", "공장이", "있는", "대상", "지원대상", "신청대상", "한함", "해당", "등", "및", "또는", "의", "인", "에"}
PARTICLE = re.compile(r"(?<=[가-힣]{2})(?:으로서|으로|로서|에게|에|을|를|의|이|가|은|는|인)$")
_NONE = {"operator": None, "value": None, "unit": None}


# ---------- 초안을 판정 입력으로 ----------
def _tidy(c: dict, row: dict) -> dict:
    """비교할 수 없는 값은 비워 '직접 확인할 조건'으로 둔다."""
    c = av.read_region(c, row.get("prefill_candidates") or [])
    v = c.get("value")
    vals = [str(x) for x in (v if isinstance(v, list) else [v])]
    if c["field"] == "BUSINESS_LOCATION" and (set(vals) <= NATIONWIDE or av.KEEP_LATER.search(c["raw_text"])):
        return {**c, **_NONE}
    if c["field"] in ("APPLICANT_TYPE", "BUSINESS_TYPE") and c.get("operator") in ("EQ", "IN"):
        if set(vals) <= TYPES:
            return {**c, "field": "BUSINESS_TYPE", "category": "BUSINESS_TYPE", "operator": "IN", "value": vals}
        return c if vals == ["예비창업자"] else {**c, **_NONE}
    return c


def _comparable(c: dict) -> dict:
    if c["field"] == "BUSINESS_LOCATION" and c.get("operator") and not ar.canon_values(ac.as_candidate(c)):
        return {**c, **_NONE}
    money = "매출" in str(c["field"]) or c["field"] in ("REVENUE", "SALES", "ANNUAL_REVENUE")
    return {**c, **_NONE} if money and "매출" not in c["raw_text"] else c  # 수출액·임금을 매출액으로 비교하지 않는다


def _size(c: dict) -> str | None:
    v = c.get("value")
    v = v[0] if isinstance(v, list) and len(v) == 1 else v
    ok = c["field"] == "BUSINESS_TYPE" and c["condition_type"] == "ELIGIBILITY" and c.get("operator") in ("IN", "EQ")
    return v if ok and isinstance(v, str) and v in FULL_SIZES else None


def _listed(conds: list[dict], text: str) -> bool:
    """기업 규모들이 원문에 '중소·중견기업', '중소기업 및 소상공인'처럼 나란히 적혀 있나. 한 기업의 규모는 하나이므로 그중 하나면 된다는 뜻이다."""
    want = {_size(c) for c in conds}
    if None in want or len(want) < 2 or not all(ar.span(c) for c in conds):
        return False
    lo, hi = min(ar.span(c)[0] for c in conds), max(ar.span(c)[1] for c in conds)
    return any(want <= {FULL_SIZES_BY_WORD[w] for w in SIZE_WORD.findall(m.group())} for m in SIZE_LIST.finditer(text, lo, hi))


def _any_size(refs: list[dict], by_id: dict[str, dict], text: str) -> list[dict]:
    """'모두'로 묶인 조건 가운데 나란히 적힌 기업 규모들만 '하나 이상'으로 묶는다."""
    hit = [t for t in refs if t["node_type"] == "CONDITION_REF" and _size(by_id.get(t["condition_id"]) or {"field": None})]
    if not _listed([by_id[t["condition_id"]] for t in hit], text):
        return refs
    one = {"node_type": "LOGICAL_GROUP", "operator": "OR", "review_status": "VERIFIED", "children": hit}
    return [one if t is hit[0] else t for t in refs if t is hit[0] or not any(t is h for h in hit)]


def draft_row(row: dict, rec: dict) -> dict:
    """초안 한 벌을 그 논리 그대로 판정할 행으로. 같은 문구에서 나온 조건 여럿은 번호를 나누고 '모두'로 묶는다."""
    seen: dict[str, dict] = {}
    conds = []
    for c in rec["row"]["gold_conditions"]:
        c = _comparable({**{k: v for k, v in _tidy(c, row).items() if k != "strength"}, "source_field": row.get("source_field"),
                         "reference_date_type": "UNKNOWN", "review_status": "VERIFIED", "verification_method": "AUTO"})
        i, k = c["gold_condition_id"], (c["field"], c.get("operator"), str(c.get("value")), c["condition_type"])
        ids = seen.setdefault(i, {})
        if k in ids:
            continue
        ids[k] = f"{i}{len(ids) + 1}" if ids else i
        conds.append({**c, "gold_condition_id": ids[k]})

    by_id, text = {c["gold_condition_id"]: c for c in conds}, row["source_text"]

    def logic(t: dict) -> dict:
        if t["node_type"] != "CONDITION_REF":
            kids = [logic(x) for x in t["children"]]
            if t["operator"] == "AND" and len(some := _any_size(kids, by_id, text)) < len(kids):
                if len(some) == 1:  # '모두' 안에 묶음 하나만 남으면 그 묶음이 곧 논리다
                    return some[0]
                kids = some
            return {**t, "review_status": "VERIFIED", "children": kids}
        refs = [{"node_type": "CONDITION_REF", "condition_id": j} for j in seen.get(t["condition_id"], {0: t["condition_id"]}).values()]
        refs = _any_size(refs, by_id, text)
        return refs[0] if len(refs) == 1 else {"node_type": "LOGICAL_GROUP", "operator": "AND", "review_status": "VERIFIED", "children": refs}
    return {**row, "gold_conditions": conds, "missed_condition_candidates": [], "gold_logic_roots": _any_size([logic(t) for t in rec["row"]["gold_logic_roots"]], by_id, text),
            "whole_notice_conditions_complete": True, "review_status": "VERIFIED", "adjudication_status": "REVIEWED_COMPLETE",
            "reviewer": ac.REVIEWER, "verification_method": "AUTO", "reviewed_at": "2026-12-24T00:00:00+09:00"}


# ---------- 신청자 한 명 판정 ----------
@lru_cache(maxsize=1)
def _short_names() -> set[str]:
    g = label_eval.rg()
    return {n["name"][:-1] for n in g.nodes.values() if n.get("level") == "SIGUNGU" and len(n["name"]) >= 3} | set(g.sido_abbr) | set(g.legacy_abbr)


def clash(c: ev.CondResult, p: ev.Profile) -> bool:
    """읽지 못한 필수 조건의 문구에 적힌 지역·기업 규모가 신청자와 맞는다고 할 수 없나. 그러면 안내로 넘기지 않는다."""
    text, g = c.evidence or "", label_eval.rg()
    have = {"중소기업"} if p.sme_status else set()
    for b in p.business_types or []:
        have |= {b} | ({"중소기업", "소기업"} if b == "소상공인" else set())
    said = {"중소기업" if m.group() == "중소" else m.group() for m in SIZE.finditer(text) if not OUT.search(text[m.end():m.end() + 6])}
    if said and not said & have:
        return True
    if c.attribute not in ADDRESS:
        return False
    mine = set(g.ancestors(p.region)) if p.region else set()
    if "비수도권" in text:
        return not mine or bool(mine & CAPITAL)
    if "수도권" in text:
        return not mine & CAPITAL
    at = [label_eval.resolve_region(m.group(1))[0] for m in PLACE.finditer(text) if not OUT.search(text[m.end():m.end() + 4])]
    short = _short_names()
    for w in re.findall("[가-힣]{2,}", text):  # '군산·김제'처럼 시·군을 뺀 이름. 겹치는 이름은 어긋난 것으로 본다
        end = text.find(w) + len(w)
        if w in short and not OUT.search(text[end:end + 4]):
            at.append(label_eval.resolve_region(w)[0] or "?")
    found = {x for x in at if x}
    if c.attribute == "region" and not found:  # 어느 지역인지 모르면 맞는다고 할 수 없다
        return not ANYWHERE.search(text)
    return bool(found) and not found & mine


def is_guide(c: ev.CondResult, p: ev.Profile) -> bool:
    if c.status != ev.UNK:
        return False
    if c.reason.startswith("제외 조건") or "중소기업 예정" in c.reason:
        return True
    return (ev.UNSUPPORTED_REASON_PREFIX in c.reason or "입력으로 확인할 수 없음" in c.reason) and not clash(c, p)


def combine(t: dict, status: dict[str, str]) -> str:
    if t["node_type"] == "CONDITION_REF":
        return status.get(t["condition_id"], ev.UNK)
    ks = [combine(k, status) for k in t.get("children") or []]
    if t["operator"] == "NOT":
        return ks[0] if ks[0] == GUIDE else {ev.SAT: ev.UNSAT, ev.UNSAT: ev.SAT}.get(ks[0], ev.UNK)
    if t["operator"] == "AND":
        return next((s for s in (ev.UNSAT, ev.UNK, GUIDE) if s in ks), ev.SAT)
    if GUIDE in ks and ev.UNSAT in ks and ev.SAT not in ks:  # 한 갈래는 어긋나고 다른 갈래는 확인된 것이 없다
        return ev.UNK
    return next((s for s in (ev.SAT, GUIDE, ev.UNK) if s in ks), ev.UNSAT)


def _have(p: ev.Profile) -> set[str]:
    have = {"중소기업"} if p.sme_status == "certified" else set()  # 확인서가 '예정'이거나 모르면 중소기업으로 확정하지 않는다
    for b in p.business_types or []:
        have |= {b} | ({"소기업"} if b == "소상공인" else set())
    return have | {x[:-2] for x in have if x in ("중소기업", "중견기업")}


def _repeats(text: str, p: ev.Profile, met: set[str]) -> bool:
    """이미 확인한 지역·규모·업력·인원을 되풀이할 뿐 새로 묻는 것이 없나. 모르는 낱말이 하나라도 남으면 아니다."""
    text = CLAUSE.sub(" ", SIZE_LAW.sub(" ", text)) if SIZE_LAW.search(text) else text
    if "employee_count" in met:
        text = STAFF.sub(" ", text)
    if "business_age" in met:
        text = YEARS.sub(" ", text)
    mine = {p.region, *label_eval.rg().ancestors(p.region)} if p.region and "region" in met else set()
    said = set()
    for w in re.findall(r"[^\s,·ㆍ・/()\[\]:*○◦❍□ㅇ<>|-]+", text.replace("<br>", " ")):
        w = w if w in SIZES | FIRMS | BODIES | FILLER else PARTICLE.sub("", w)
        if w not in FILLER and not (mine and label_eval.resolve_region(w)[0] in mine):
            said.add(w)
    anyone = "예비창업자" in said  # '기업 및 예비창업자'는 누구나라는 뜻이다
    said.discard("예비창업자")
    if not said <= SIZES | FIRMS | BODIES:
        return False
    if said & SIZES and not (anyone and p.pre_founder):
        return bool(said & _have(p))
    if anyone and p.pre_founder:
        return True
    return not p.pre_founder if said & FIRMS else not said and not anyone and ("국내" in text or "전국" in text or bool(mine))


def is_future(text: str, p: ev.Profile) -> bool:
    """앞으로 하겠다는 말만 적은 문구인가. '수출 실적이 있거나 수출 예정인'처럼 또는으로 이어지면 마지막 갈래만 본다."""
    last = re.split(r"거나|또는", text)[-1]
    if not FUTURE.search(last) or NOW.search(last) or FACT.search(text):
        return False
    return p.pre_founder is True if FOUNDING.search(last) else True


def settled(c: ev.CondResult, p: ev.Profile, met: set[str]) -> bool:
    """안내로 넘긴 조건 가운데 신청 자격으로 따로 확인할 것이 없는 것. met는 이 초안에서 이미 충족한 속성이다."""
    if c.reason.startswith("제외 조건"):  # 신청자가 말하지 않은 제외 조건은 판정을 낮추지 않는다
        return True
    text = " ".join((c.evidence or "").split())
    if c.attribute == "document_submission" and PAPERS.search(text) and not PAPERS_NEED.search(text):
        return True
    if "중소기업 예정" in c.reason:
        return False
    if text in AUDIENCE:
        return not p.pre_founder
    if is_future(text, p):
        return True
    return bool(AFTER.search(text) or ALLOWS.search(text) or REGARDLESS.search(text) or QUOTA.search(text)) or _repeats(text, p, met)


def _met(r: dict) -> set[str]:
    return {c.attribute for c in r["conditions"] if c.status == ev.SAT}


def judge(notice: dict, p: ev.Profile, today: date) -> tuple[str, dict]:
    r = ev.evaluate_notice(notice, p, label_eval.rg(), today=today)
    if r["verdict"] in (ev.NOT_ELIGIBLE, ev.ELIGIBLE):
        return (BAD if r["verdict"] == ev.NOT_ELIGIBLE else OK), r
    status = {c.cond_id: GUIDE if is_guide(c, p) else c.status for c in r["conditions"]}
    reqs = notice.get("gold_requirements") or []
    passed = reqs and not set(r["reasons"]) & BLOCKED and all(combine(q["logic_tree"], status) in (ev.SAT, GUIDE) for q in reqs)
    if not passed:
        return ASK, r
    left = {c.cond_id: ev.SAT if status[c.cond_id] == GUIDE and settled(c, p, _met(r)) else status[c.cond_id] for c in r["conditions"]}
    known = any(c.status == ev.SAT or status[c.cond_id] == GUIDE and is_future(" ".join((c.evidence or "").split()), p) for c in r["conditions"])
    done = set(r["reasons"]) <= ev.BASIC_MET_REASONS and known
    return (OK if done and all(combine(q["logic_tree"], left) == ev.SAT for q in reqs) else BASIC), r


def _notices(rows: list[dict], firm_region: bool) -> dict[str, dict]:
    gold, out = engine_input(rows, True), {}
    for nid in gold:
        n = {"notice_id": nid, "source": "BIZINFO", "conditions": [], "text_requirements": "unparsed"}
        gold_bridge.attach([n], {nid: gold[nid]})
        for c in (c for q in n.get("gold_requirements") or [] for c in q["conditions"]):
            if firm_region and c["attribute"] == "region" and c.get("operator"):  # 세 번 모두 필수로 읽은 지역은 '소재'라는 말이 없어도 필수다
                c.update(strength="hard", strength_basis="REVIEWED_EXPLICIT")
        out[nid] = n
    return out


class Judge:
    """공고 묶음을 한 번 준비해 두고 신청자마다 판정한다. reads는 {공고 번호: 초안} 세 벌."""

    def __init__(self, rows: list[dict], reads: list[dict[str, dict]], today: date | None = None):
        self.today, self.unread, self.ids = today or date.today(), {}, [r["notice_id"] for r in rows]
        names = {r["notice_id"]: [x for x in auto_regions.title_regions(r) if x] for r in rows}
        self.titles = {i: ar._region(x[-1]) for i, x in names.items() if x}
        closed, drafts = [], [[] for _ in reads]
        for row in rows:
            nid = row["notice_id"]
            row, recs = auto_regions.prepare(row, [d.get(nid) for d in reads])
            self.unread[nid] = auto_regions.unread_region(row, recs)
            if done := av.close_row(row, recs)[0]:
                closed.append(done)
            for k, rec in enumerate(recs):
                if rec and rec.get("row") and not rec.get("error"):
                    r, one = av.settle_gwangju(row, [rec])
                    drafts[k].append(draft_row(r, one[0]))
        self.closed, self.drafts = _notices(closed, True), [_notices(d, False) for d in drafts]

    def verdict(self, nid: str, p: ev.Profile) -> tuple[str, list[str]]:
        """(네 구분 가운데 하나, 까닭이나 안내)."""
        if nid in self.closed:
            v, r = judge(self.closed[nid], p, self.today)
            if v == BAD:
                return BAD, [c.reason for c in r["conditions"] if c.status == ev.UNSAT]
        said = [judge(d[nid], p, self.today) if nid in d else (ASK, None) for d in self.drafts]
        first = next((r for _, r in said if r), {"conditions": []})
        if sum(v in (OK, BASIC) for v, _ in said) < 2 or any(v == BAD for v, _ in said):
            return ASK, [f"{c.evidence}: {c.reason}" for c in first["conditions"] if c.status != ev.SAT and not is_guide(c, p)]
        far = self.unread.get(nid)
        if far and not (p.region and far in {p.region, *label_eval.rg().ancestors(p.region)}):
            return ASK, ["원문에 지역 조건이 있지만 자동으로 읽지 못함"]
        if all(v == OK for v, _ in said):
            if not self._other_title_region(nid, p):
                notes = [(c, " ".join((c.evidence or "").split())) for c in first["conditions"] if is_guide(c, p) and settled(c, p, _met(first))]
                return OK, [("해당하면 신청 불가: " if c.reason.startswith("제외 조건") else "참고: ") + t for c, t in notes
                            if c.reason.startswith("제외 조건") or t not in AUDIENCE and not _repeats(t, p, _met(first))]
            return BASIC, ["공고 제목의 지역이 사업장 지역과 다름. 지역 제한이 있는지 공고에서 확인"]
        left = [r for v, r in said if v == BASIC] or [first]  # 개별 조건을 찾은 초안의 것을 보인다
        return BASIC, [str(c.evidence) for c in left[0]["conditions"] if is_guide(c, p) and not settled(c, p, _met(left[0]))]

    def _other_title_region(self, nid: str, p: ev.Profile) -> bool:
        """제목이 다른 지역인데 그 지역을 판정에 쓴 초안이 없나."""
        used = any(c["attribute"] == "region" and c.get("operator") for d in self.drafts if nid in d
                   for q in d[nid].get("gold_requirements") or [] for c in q["conditions"])
        at = self.titles.get(nid)
        return bool(at) and not used and not (p.region and at in {p.region, *label_eval.rg().ancestors(p.region)})
