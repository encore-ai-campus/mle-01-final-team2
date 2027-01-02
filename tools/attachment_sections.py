"""첨부 공고문을 제목 줄로 나눈다. 추출(extract_attachment_text)과 정리(preprocess_notices)가 함께 쓴다."""
from __future__ import annotations

import re

SECTION_RULES = [
    ("ELIGIBILITY", re.compile(r"신청\s*자격|지원\s*자격|지원\s*대상|신청\s*대상|참여\s*대상|참가\s*대상|참가\s*자격|참여\s*자격|모집\s*대상|입점\s*자격|신청\s*요건|지원\s*요건")),
    ("EXCLUSION", re.compile(r"(?:공통\s*)?(?:제외\s*대상|신청\s*제외|지원\s*제외|선정\s*제외|결격|참여\s*제한|지원\s*불가|제한\s*대상)")),
    ("DOCUMENT", re.compile(r"제출\s*서류|구비\s*서류|신청\s*서류|첨부\s*서류")),
    ("CRITERION", re.compile(r"평가\s*(기준|항목|방법)|선정\s*(기준|방법|절차)|심사\s*(기준|방법)")),
    ("BENEFIT", re.compile(r"지원\s*(내용|규모|한도|금액)|지원\s*조건|융자\s*(한도|조건)")),
    ("PERIOD", re.compile(r"신청\s*기간|접수\s*기간|모집\s*기간|공고\s*기간")),
    ("METHOD", re.compile(r"신청\s*방법|접수\s*방법|제출\s*방법|신청\s*절차")),
    ("CONTACT", re.compile(r"문\s*의\s*처|문의\s*사항|담당\s*(부서|자)")),
]
_SYM = r"[^0-9A-Za-z가-힣]*"  # 글머리 기호·괄호·사설 영역 문자(hwp 글머리) 등 글자가 아닌 접두를 모두 허용한다
_HEAD_PREFIX = re.compile(rf"^{_SYM}(?:(?:\d{{1,2}}[.)]|[가-하][.)])\s*)?{_SYM}(?:[mO]\s+(?=[가-힣]))?")  # PDF 글머리가 'm'으로 읽히는 경우 포함
_LABEL_END = re.compile(r"\s*[)\]】:：]")
# "결격사유가 없어야 함", "지원제외 대상에 해당하지 않는 기업"은 제외 목록의 제목이 아니라 자격을 적은 문장이다.
# 제목으로 읽어 그 뒤의 창업기업 자격이 통째로 제외 대상이 됐다(2027-01-02 운영, 신촌 청년푸드스토어)
_CONDITION = re.compile(r"[^:：]{0,30}?(?:해당\s*(?:하지|되지|사항이|사항)?\s*(?:않는|않아야|않으며|않을\s*것|없는|없어야|없을\s*것)|(?:사유|대상|제한)\S{0,2}\s*(?:없어야|없는|없을\s*것|없으며))")
_LIST_NEXT = re.compile(r"다음|아래|각\s*호|[:：]")  # 뒤에 제외 목록이 이어지는 제목


def is_condition(line: str) -> bool:
    """제외·결격이라는 말로 시작하지만 그런 사정이 없어야 한다는 자격 문장인가."""
    return bool(_CONDITION.match(line)) and not _LIST_NEXT.search(line)


def find_sections(text: str, page_offsets: list[int] | None = None) -> list[dict]:
    """제목처럼 보이는 줄(짧고 키워드로 시작)을 찾아 후보 구간의 위치를 기록한다. 확정이 아니다."""
    heads = []
    pos = 0
    for ln in text.split("\n"):
        start = pos
        pos += len(ln) + 1
        if ln.startswith("=== p."):
            continue
        body = _HEAD_PREFIX.sub("", ln, count=1)
        if not body:
            continue
        for label, rx in SECTION_RULES:
            m = rx.match(body[:25])
            if m and label == "EXCLUSION" and is_condition(body):
                continue
            # 짧은 줄이거나, 키워드 바로 뒤에 ')' ':' 가 붙은 '제목: 값' 형태만 제목으로 본다
            if m and (len(ln) <= 45 or _LABEL_END.match(body, m.end())):
                heads.append((start, label, ln))
                break
    out = []
    for k, (start, label, ln) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(text)
        sec = {"label": label, "heading": ln, "start": start, "end": end, "chars": end - start}
        if page_offsets:
            sec["page"] = max(i for i, o in enumerate(page_offsets, 1) if o <= start)
        out.append(sec)
    return out


def repair_sections(sections: list[dict], text: str) -> list[dict]:
    """예전에 나눠 저장한 구역에서 자격 문장을 제목으로 잘못 읽은 것만 앞 구역에 도로 붙인다. 나머지 구역은 그대로 둔다."""
    out: list[dict] = []
    for s in sections:
        if s.get("label") != "EXCLUSION" or not is_condition(_HEAD_PREFIX.sub("", s.get("heading") or "", count=1)):
            out.append(s)
            continue
        inner = [{**x, "start": x["start"] + s["start"], "end": x["end"] + s["start"]} for x in find_sections(text[s["start"]:s["end"]])]
        if out and out[-1]["end"] == s["start"]:
            out[-1] = {**out[-1], "end": inner[0]["start"] if inner else s["end"]}
            out[-1]["chars"] = out[-1]["end"] - out[-1]["start"]
        out += [{**x, "page": s["page"]} if "page" in s else x for x in inner]
    return out
