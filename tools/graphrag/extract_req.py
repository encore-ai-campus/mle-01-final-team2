"""규칙 기반 요건 후보 추출기 (2단계, 기계 후보).

출력은 정답이 아니라 **검수 전 후보**다. 모든 후보에 원문 문장(evidence_text, 수정 없이 복사)과 위치를 붙이고,
추출 직후 evidence_text가 원문에 그대로 있는지 100% 검사한다. 정답 라벨링 때는 이 결과를 라벨러에게 보여 주지 않는다(가이드 원칙).

사용: python tools/graphrag/extract_req.py   -> data/graph/requirement_candidates.jsonl, requirement_candidates_report.json,
                                              data/graph/conflicts_kstartup_business_age.csv
"""
from __future__ import annotations

import csv
import glob
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from graphrag.data import BIZ, _jsonl, KST  # noqa: E402
from graphrag.evaluator import parse_business_age_options  # noqa: E402
from graphrag.regions import REPO, RegionGraph  # noqa: E402
from graphrag.social_economy import SOCIAL_ECONOMY  # noqa: E402

OUT = REPO / "data" / "graph"
RG = RegionGraph()

R_BAGE = re.compile(r"(?:업력|창업|설립)[^\n]{0,14}?(\d{1,2})\s*년\s*(이내|미만|이하)")
R_BAGE2 = re.compile(r"(\d{1,2})\s*년\s*(이내|미만|이하)[^\n]{0,8}?(?:창업|기업|업력)")
R_AGE = re.compile(r"만\s*(\d{1,2})\s*세\s*(이하|이상|미만|초과)")
R_LAW = re.compile(r"[「｢『]([^」｣』\n]{2,40})[」｣』]\s*((?:제\s*\d+\s*조(?:의\s*\d+)?)(?:\s*제\s*\d+\s*항)?)?")
R_EXCL = re.compile(r"제외|신청\s*불가|지원\s*불가|참여\s*제한|결격|불가능|제한\s*대상")
# Post-award sanctions and application procedure are not eligibility exclusions.
R_POST_SELECTION = re.compile(r"선정\s*취소|지원금\s*환수|환수\s*조치|제재를?\s*받|손해배상|개인정보.{0,30}(?:파기|보관)")
# 등록증·확인서·인증서처럼 서류 이름만 있는 것은 인증 조건이 아니다(개발용 정답 30건에서 오탐 27개 중 다수, 사용자 결정 2026-12-01, 팀 검토 전)
R_CERT = re.compile(r"벤처기업|이노비즈|메인비즈|소상공인\s*확인")
# 인증 낱말 바로 앞이 한글 음절·영숫자면 기관명 등 다른 이름의 일부다("중소벤처기업부").
# str.isalnum()은 가운뎃점으로 쓰는 'ㆍ'(U+318D)와 ①·③ 같은 원 숫자도 참으로 봐서 "중소ㆍ벤처기업"을 지웠다(2026-12-07)
_NAME_CHAR = re.compile(r"[가-힣A-Za-z0-9]")


def _glued_to_name(line: str, at: int) -> bool:
    return at > 0 and bool(_NAME_CHAR.fullmatch(line[at - 1]))
# 인증·확인서를 발급받아야 성립하는 지위는 certification(CERTIFICATION)이다(설계서 4.3 분류 원칙 O-07, 검토목록 B-7).
# 사회적경제 기업(사회적기업·마을기업·자활기업과 그 예비)도 지정·인정을 받아야 성립하므로 인증이다
# (사용자 결정 2026-12-01, 팀 검토 전 — docs/meetings/MEETING_조건추출_채점규칙_결정시트_2026-12-01.md 1-2 ①. 같은 날 ②에서 바꿈)
CERTIFIED_STATUS = {"여성기업", "장애인기업"} | SOCIAL_ECONOMY
SIZE_TERMS = {"중소기업", "소상공인", "중견기업", "소기업", "중기업"}  # 규모(company_size)
# 규모·인증이 아닌 사업 형태(business_type). 정답 v1.1의 BUSINESS_TYPE 값 표기를 따른다(사용자 결정 2026-12-01, 팀 검토 전)
# "창업기업"은 거의 모든 창업 공고에 나오는 일반 낱말이라 뺐다(개발용 30건에서 맞힘 1, 오탐 2)
BUSINESS_TERMS = {"예비창업자", "협동조합", "사회적협동조합", "소비자생활협동조합", "소셜벤처기업"}
R_IN_LAW_NAME = re.compile(r"\s*(?:기본법|법|육성법|육성에|확인)")  # 괄호 없는 법령 이름 속 낱말("협동조합 기본법")·확인서
# "중소ㆍ중견기업", "중ㆍ소기업"처럼 한 낱말로 묶인 규모는 IN 목록으로 푼다
SIZE_PAIRS = {"중소중견기업": ["중소기업", "중견기업"], "중소기업": ["중기업", "소기업"]}
R_SIZE = re.compile(r"(\(예비\)\s*)?(중소\s*[ㆍ·]\s*중견기업|중\s*[ㆍ·]\s*소기업|"
                    + "|".join(sorted(SIZE_TERMS | BUSINESS_TERMS | CERTIFIED_STATUS, key=len, reverse=True)) + ")")
R_LOC_KW = re.compile(r"소재|관내|거주|본사|주소|사업장|소재지|이전")
# 지역 이름 뒤에 바로 붙은 소재 문구("칠곡군 내 사업장", "경남 도내에 소재하고 있는", "서울에 소재(본사 기준)한")까지 조건 문구로 본다
R_LOC_TAIL = re.compile(r"(?P<sd>시|도)?(?P<rest>(?:\s*(?:관내|도내|내|지역))?(?:(?:\s*에)?\s*(?:사업장|소재지|소재(?:\([^)\n]{0,20}\))?(?:하고\s*있는|하는|한)?))?)")
R_RESIDE = re.compile(r"(?:시|도)?\s*(?:에\s*)?거주")
# 업종: "핀테크 분야 사업을 영위하고", "중점분야: 바이오·헬스, AI·빅데이터", 목록 줄 "- 제조업(스마트제조 등)"
R_IND_FIELD = re.compile(r"([가-힣A-Za-z·]{2,15})\s*분야\s*(?:사업을\s*영위하(?:고|는)|기업)")
R_IND_FOCUS = re.compile(r"중점\s*분야\s*[:：]\s*([^\n※]{2,80})")
R_IND_ITEM = re.compile(r"^[-•·▪○]\s*([가-힣A-Za-z, ]{1,20}?(?:산업|(?<!기)업))(\([^)\n]{0,40}\))?(?:\s*등)?$")  # "…기업"은 업종이 아니다
R_LAW_NAME = re.compile(r"[「｢『][^」｣』\n]{1,60}[」｣』]")
# 규모 낱말 바로 앞의 근거 법령("「중소기업기본법」 제2조에 따른 중소기업", "중소기업기본법에 의한 중소기업")은 조건 문구에 넣는다
R_LAW_PREFIX = re.compile(r"(?:[「｢『][^」｣』\n]{1,60}[」｣』]|[가-힣]{2,30}법)(?:\s*(?:제\s*\d+\s*조(?:의\s*\d+)?(?:\s*제\s*\d+\s*항)?|및|시행령))*"
                          r"\s*(?:에\s*따른|에\s*의한|에\s*의거한|상의)\s*$")
R_TAIL = re.compile(r"(?:의|인|된|한)?\s*(?:중소)?(?:기업|업체|사업자|창업자)")
R_SENT_END = "에이가의은는을를로과와도내권시도구군,·/()[]\"'“”‘’ \n.:;"

OP = {"이내": "LTE", "이하": "LTE", "미만": "LT", "이상": "GTE", "초과": "GT"}


def region_names() -> list[tuple[str, str | None, bool]]:
    """(표기, 개념ID or None, 모호) 목록. 모호한 표기는 개념을 확정하지 않는다."""
    by_name: dict[str, list[str]] = {}
    for rid, n in RG.nodes.items():
        if n.get("level") in ("SIDO", "SIGUNGU"):
            by_name.setdefault(n["name"], []).append(rid)
    out = []
    for name, ids in by_name.items():
        if len(name) >= 3:
            out.append((name, ids[0] if len(ids) == 1 else None, len(ids) > 1))
    for ab, rid in RG.sido_abbr.items():
        if ab != "전국" and len(ab) >= 2:
            out.append((ab, rid, False))
    out += [("광주", None, True), ("고성", None, True)]  # 광주(경기 광주시/구 광주광역시), 고성(강원/경남)은 모호
    out.sort(key=lambda x: -len(x[0]))
    return out


NAMES = region_names()


def find_regions(sent: str, with_pos: bool = False) -> list[tuple]:
    found, used = [], []
    for name, rid, amb in NAMES:
        i = sent.find(name)
        while i != -1:
            end = i + len(name)
            nxt = sent[end] if end < len(sent) else " "
            prev = sent[i - 1] if i > 0 else " "
            if nxt in R_SENT_END and not ("가" <= prev <= "힣" and len(name) <= 2) and not any(a <= i < b for a, b in used):
                found.append((name, rid, amb, i) if with_pos else (name, rid, amb))
                used.append((i, end))
                break
            i = sent.find(name, i + 1)
    return found


def lines_of(text: str):
    pos = 0
    for raw in text.split("\n"):
        s = raw.strip()
        if s:
            yield pos + raw.index(s[0]), s
        pos += len(raw) + 1


def evid(line: str, m: re.Match | None = None) -> str:
    if len(line) <= 400 or m is None:
        return line[:400]
    a = max(0, m.start() - 150)
    return line[a:m.end() + 150]


R_BAGE_KEY = re.compile(r"업력|창업|설립")


def with_tail(line: str, m: re.Match) -> tuple[int, int]:
    """업력 문구 뒤에 바로 붙은 대상 명사(…의 기업)까지 조건 문구로 본다.

    문구는 숫자 바로 앞의 업력 낱말부터 잡는다. "예비창업자 또는 창업 1년 미만"에서 "예비창업자"의 "창업"부터 잡으면
    "창업자 또는 창업 1년 미만"처럼 낱말 가운데가 잘린다."""
    start = m.start()
    if m.re is R_BAGE:
        keys = list(R_BAGE_KEY.finditer(line, m.start(), m.start(1)))
        if keys:
            start = keys[-1].start()
    t = R_TAIL.match(line, m.end())
    return start, t.end() if t else m.end()


def size_value(m: re.Match) -> tuple[str, list[str]]:
    """규모·사업 형태 낱말 → (대표 낱말, 값 목록). "(예비)사회적기업"은 [사회적기업, 예비사회적기업]."""
    word = re.sub(r"\s+", "", m.group(2))
    key = re.sub(r"[ㆍ·]", "", word)
    if key in SIZE_PAIRS and word != key:
        return SIZE_PAIRS[key][0], SIZE_PAIRS[key]
    return (word, [word, "예비" + word]) if m.group(1) else (word, [word])


R_LIST_SEP = re.compile(r"^[\s,，ㆍ·/]*(?:및|와|과)?[\s,，ㆍ·/]*$")


def region_lists(line: str) -> list[list[tuple]]:
    """줄 안의 지역을 나열 단위로 묶는다. 쉼표·가운뎃점·"및"으로만 이어진 지역은 한 목록이다."""
    found = sorted(find_regions(line, with_pos=True), key=lambda x: x[3])
    groups: list[list[tuple]] = []
    for f in found:
        prev = groups[-1][-1] if groups else None
        if prev and R_LIST_SEP.match(line[prev[3] + len(prev[0]):f[3]]):
            groups[-1].append(f)
        else:
            groups.append([f])
    return groups


def region_span(line: str, at: int, end: int) -> tuple[int, int, bool]:
    """(시작, 끝, 거주 여부). 거주는 사업장 소재지가 아니라 신청자 거주지(RESIDENCE)다."""
    if R_RESIDE.match(line, end):
        return at, end, True
    t = R_LOC_TAIL.match(line, end)
    return at, (t.end() if t and t.group("rest") else end), False


def size_span(line: str, m: re.Match) -> tuple[int, int]:
    """규모 낱말의 조건 문구 위치. 앞에 근거 법령이 붙어 있으면 법령부터 잡는다."""
    p = R_LAW_PREFIX.search(line[:m.start()])
    return (p.start() if p else m.start()), m.end()


R_HOME = re.compile(r"(?<![가-힣])(?:도내|관내)|사업장을\s*둔")  # 지역 이름 없이 소관 기관 지역을 가리키는 말(결정 시트 1-3)
_HOME: dict[str, str] | None = None


def home_region(notice_id: str) -> str | None:
    """기업마당 공고의 소관 기관 시도 개념 ID(REGION:…). 없으면 None. K-Startup은 소관 지역 필드가 없다."""
    global _HOME
    if _HOME is None:
        _HOME = {}
        try:
            run = (BIZ / "raw" / "LATEST").read_text().strip()
            for r in _jsonl(BIZ / "parsed" / run / "notices.jsonl"):
                code = r.get("jurisdiction_sido_code")
                if code and f"REGION:{code}" in RG.nodes:
                    _HOME[r["notice_id"]] = f"REGION:{code}"
        except OSError:
            pass
    return _HOME.get(notice_id)


def extract(text: str, notice_id: str, source: str, origin: str, section: str, kind: str, home: str | None = None) -> list[dict]:
    """home: 소관 기관 지역 개념 ID. 주면 지역 이름 없는 "도내·관내·사업장을 둔"을 그 지역 조건으로 낸다(사용자 결정 2026-12-01, 팀 검토 전)."""
    res = []
    seen: set[tuple[str, str]] = set()  # 한 구역에서 같은 규모·사업 형태 값은 처음 나온 곳 한 번만(같은 낱말이 설명 문장에 되풀이된다)

    def add(rule, attr, op, value, concept, amb, ev, pos, span=None):
        row = {"notice_id": notice_id, "source": source, "evidence_origin": origin, "section": section, "kind": kind,
               "rule_id": rule, "attribute": attr, "operator": op, "value": value, "concept": concept, "ambiguous": amb,
               "evidence_text": ev, "char_start": pos, "extraction_method": "rule", "review_status": "unreviewed"}
        if span:  # 조건 문구(근거 문장 안의 좁은 위치, text 기준)
            row["phrase_start"], row["phrase_text"] = pos + span[0], line[span[0]:span[1]]
        res.append(row)

    for pos, line in lines_of(text):
        in_law = [(m.start(), m.end()) for m in R_LAW_NAME.finditer(line)]
        for m in list(R_BAGE.finditer(line)) + list(R_BAGE2.finditer(line)):
            add("bage_years", "business_age", OP[m.group(2)], {"value": int(m.group(1)), "unit": "YEAR"}, None, False, evid(line, m), pos,
                with_tail(line, m))
            break
        for m in R_AGE.finditer(line):
            add("founder_age", "founder_age", OP[m.group(2)], {"value": int(m.group(1)), "unit": "YEAR"}, None, False, evid(line, m), pos,
                (m.start(), m.end()))
        groups = region_lists(line)
        if home and not groups and kind == "ELIGIBILITY" and home in RG.nodes:
            m = R_HOME.search(line)
            if m:
                add("region_home", "region", "WITHIN", {"label": m.group(0), "name": RG.nodes[home]["name"]}, home, False, evid(line), pos,
                    (m.start(), m.end()))
        for group in groups:
            name, rid, amb, at = group[-1]
            a, b, reside = region_span(line, at, at + len(name))
            a = group[0][3]
            # 소재 낱말이 없는 줄도 지역 이름 바로 뒤에 "지역·관내·내"가 붙으면("진주시 지역의") 지역 조건으로 본다
            if R_LOC_KW.search(line) or reside or b > at + len(name):
                attr = "residence" if reside else "region"
                if len(group) == 1:
                    value = {"label": name, "name": RG.nodes[rid]["name"] if rid and rid in RG.nodes else None}  # name: 정식 지역 이름
                    add("residence" if reside else "region_loc", attr, "WITHIN", value, rid, amb, evid(line), pos, (a, b))
                else:  # "서울특별시, 인천광역시, 경기도" → 셋 중 하나(IN). EQ 셋을 AND로 묶으면 아무도 충족할 수 없다(2026-12-01)
                    names = [RG.nodes[r]["name"] if r and r in RG.nodes else n for n, r, _, _ in group]
                    value = {"label": group[0][0], "labels": names, "concepts": [r for _, r, _, _ in group]}
                    add("region_list", attr, "IN", value, None, any(x[2] for x in group), evid(line), pos, (a, b))
        for m in R_LAW.finditer(line):
            add("law_cite", "law_reference", "CITES", {"law": m.group(1).strip(), "article": (m.group(2) or "").replace(" ", "") or None}, None, False, evid(line, m), pos)
        if kind == "EXCLUSION" or (kind == "ELIGIBILITY" and R_EXCL.search(line)):
            if R_EXCL.search(line) and not R_POST_SELECTION.search(line):
                add("exclusion_text", "exclusion", "TEXT_ONLY", {"text_only": True}, None, False, evid(line, R_EXCL.search(line)), pos)
        for m in R_CERT.finditer(line):
            # An organization/another entity's name is not an applicant certificate.
            # Reuse the law-name spans also checked for company-size terms below.
            if (R_EXCL.search(line) or _glued_to_name(line, m.start())
                    or any(a <= m.start() < b for a, b in in_law)):
                continue
            add("certification", "certification", "EXISTS", {"label": m.group(0)}, None, False, evid(line, m), pos, (m.start(), m.end()))
            break  # Preserve the existing single-certificate-candidate-per-line contract.
        # 「중소기업기본법」처럼 법령 이름 속 규모 낱말은 조건이 아니다(임시 기본값 2026-11-28, 팀 검토 전).
        # 한 줄에 여러 형태가 있으면 모두 잡는다(2026-12-01부터)
        for m in R_SIZE.finditer(line):
            if (kind != "ELIGIBILITY" or R_EXCL.search(line)
                    or any(a <= m.start() < b for a, b in in_law) or R_IN_LAW_NAME.match(line, m.end())):
                continue
            if not m.group(1) and m.start() > 0 and "가" <= line[m.start() - 1] <= "힣":
                continue  # 낱말 속("일반협동조합은 … 제외")은 그 형태가 아니다(2026-12-01)
            label, labels = size_value(m)
            if ("size", "|".join(labels)) in seen:
                continue
            seen.add(("size", "|".join(labels)))
            value = {"label": label, "labels": labels} if len(labels) > 1 else {"label": label}
            op = "IN" if len(labels) > 1 else "IS_A"
            if label in CERTIFIED_STATUS:
                add("certification", "certification", "EXISTS" if op == "IS_A" else op, value, None, False, evid(line, m), pos, size_span(line, m))
            elif label in BUSINESS_TERMS:
                add("business_type", "business_type", op, value, None, False, evid(line, m), pos, size_span(line, m))
            else:
                add("company_size", "company_size", op, value, None, False, evid(line, m), pos, size_span(line, m))
        if kind == "ELIGIBILITY" and not R_EXCL.search(line):
            for m in R_IND_FIELD.finditer(line):
                add("industry_field", "industry", "IS_A", {"label": m.group(1)}, None, False, evid(line, m), pos, (m.start(), m.end()))
            m = R_IND_FOCUS.search(line)
            if m:
                items = [x.strip() for x in re.split(r"[,，]", m.group(1)) if x.strip()]
                if 1 <= len(items) <= 12:
                    add("industry_focus", "industry", "IN" if len(items) > 1 else "IS_A", {"label": items[0], "labels": items}, None, False,
                        evid(line, m), pos, (m.start(1), m.start(1) + len(m.group(1).rstrip())))
            m = R_IND_ITEM.match(line)
            if m:
                add("industry_item", "industry", "IS_A", {"label": m.group(1).strip()}, None, False, evid(line, m), pos, (m.start(1), m.end(2) if m.group(2) else m.end(1)))
    return res


def run() -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    cands: list[dict] = []
    texts: dict[tuple, str] = {}
    run_id = (BIZ / "raw" / "LATEST").read_text().strip()
    for r in _jsonl(BIZ / "parsed" / run_id / "notices.jsonl"):
        t = r.get("eligibility_criteria_text") or ""
        texts[(r["notice_id"], "eligibility_api")] = t
        cands += extract(t, r["notice_id"], "BIZINFO", "API", "eligibility_api", "ELIGIBILITY")
    ed = sorted(glob.glob(str(BIZ / "extracted" / "*")))
    if ed:
        ed = Path(ed[-1])
        for it in json.loads((ed / "extraction_report.json").read_text(encoding="utf-8"))["items"]:
            if it["status"] not in ("OK", "OK_OCR"):
                continue
            try:
                t = (ed / it["text_file"]).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for s in it["sections"]:
                if s["label"] in ("ELIGIBILITY", "EXCLUSION"):
                    seg = t[s["start"]:s["end"]]
                    key = (it["notice_id"], f"att_{s['label'].lower()}_{s['start']}")
                    texts[key] = seg
                    cands += extract(seg, it["notice_id"], "BIZINFO", "ATTACHMENT_OCR" if it["status"] == "OK_OCR" else "ATTACHMENT",
                                     f"att_{s['label'].lower()}", s["label"])
    kst = _jsonl(KST)
    for r in kst:
        nid = f"KSTARTUP:{r['announcement_id']}"
        t = (r.get("eligibility_text") or "").replace("\r\n", "\n").replace("\r", "\n")
        texts[(nid, "eligibility_api")] = t
        cands += extract(t, nid, "KSTARTUP", "API", "eligibility_api", "ELIGIBILITY")
    # K-Startup 첨부 공고문(사람이 받아 tools/import_kstartup_attachments.py로 읽은 것)의 자격·제외 구간
    from .data import KST_EXTRACTED, attachment_sections, read_extraction
    ked, katt = read_extraction(KST_EXTRACTED)
    for nid, items in katt.items():
        for label, origin, start, seg in attachment_sections(ked, items, labels=("ELIGIBILITY", "EXCLUSION")):
            texts[(nid, f"att_{label.lower()}_{start}")] = seg
            cands += extract(seg, nid, "KSTARTUP", origin, f"att_{label.lower()}", label)
    # 원문 일치 검사: evidence_text가 해당 구간 텍스트에 그대로 있어야 한다
    bad = 0
    by_notice_sections: dict[str, list[str]] = {}
    for (nid, _), t in texts.items():
        by_notice_sections.setdefault(nid, []).append(t)
    for c in cands:
        if not any(c["evidence_text"] in t for t in by_notice_sections.get(c["notice_id"], [])):
            bad += 1
            c["review_status"] = "evidence_not_found"
    for i, c in enumerate(cands):
        c["candidate_id"] = f"RC-{i:06d}"
    (OUT / "requirement_candidates.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cands) + "\n", encoding="utf-8")
    # 커버리지
    notices_by_src = {"BIZINFO": len({k[0] for k in texts if k[0].startswith("BIZINFO")}), "KSTARTUP": len(kst)}
    with_c = {s: len({c["notice_id"] for c in cands if c["source"] == s}) for s in notices_by_src}
    by_attr = Counter((c["source"], c["attribute"]) for c in cands)
    conflicts = kstartup_conflicts(kst, cands)
    rep = {"candidates": len(cands), "evidence_not_found": bad, "notices": notices_by_src, "notices_with_candidate": with_c,
           "by_source_attribute": {f"{k[0]}:{k[1]}": v for k, v in sorted(by_attr.items())},
           "ambiguous_region_candidates": sum(1 for c in cands if c["attribute"] == "region" and c["ambiguous"]),
           "unresolved_region_candidates": sum(1 for c in cands if c["attribute"] == "region" and not c["concept"]),
           "kstartup_business_age_conflict": conflicts}
    (OUT / "requirement_candidates_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


def kstartup_conflicts(kst: list[dict], cands: list[dict]) -> dict:
    """구조화 업력(biz_enyy)의 최대 옵션과 본문에서 뽑은 업력 상한이 어긋나는 공고(CQ-13 source_conflict 후보)."""
    txt: dict[str, list[dict]] = {}
    for c in cands:
        if c["source"] == "KSTARTUP" and c["attribute"] == "business_age":
            txt.setdefault(c["notice_id"], []).append(c)
    rows, cnt = [], Counter()
    for r in kst:
        nid = f"KSTARTUP:{r['announcement_id']}"
        ba = parse_business_age_options(r.get("business_age_raw"))
        if not ba or nid not in txt:
            cnt["no_text_or_unparsed"] += 1
            continue
        mx = ba["max_years"]
        tn = [c["value"]["value"] for c in txt[nid] if c["operator"] in ("LTE", "LT")]
        if not tn or mx is None:
            cnt["no_upper_bound_in_text"] += 1
            continue
        tmin, tmax = min(tn), max(tn)
        kind = "consistent" if (tmax == mx or tmin == mx) else ("text_narrower" if tmax < mx else "text_wider")
        cnt[kind] += 1
        if kind != "consistent":
            rows.append({"notice_id": nid, "title": r["title"], "structured_max_years": mx, "structured_raw": r["business_age_raw"],
                         "text_bounds": ";".join(map(str, sorted(set(tn)))), "kind": kind, "evidence": txt[nid][0]["evidence_text"][:160]})
    with open(OUT / "conflicts_kstartup_business_age.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["notice_id", "title", "structured_max_years", "structured_raw", "text_bounds", "kind", "evidence"])
        w.writeheader()
        w.writerows(rows)
    return dict(cnt)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
