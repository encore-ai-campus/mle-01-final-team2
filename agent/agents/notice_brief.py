"""찾은 공고 여러 건의 지원 금액·신청 기간·신청 방법·제출 서류를 모델 없이 답하는 규칙(2026-12-24, 팀 검토 전).

"내 조건으로 신청 가능한 공고 찾아주고 지원 금액도 알려줘"처럼 판정과 내용을 함께 물으면, 판정이 고른 공고(최대 3건)가 공고 질의의
범위로 넘어온다. 전에는 질문 전체로 원문을 찾아 '신청'이라는 말에 끌린 신청 방법 구역만 모델에 넘어갔고, 금액 원문이 없어
"근거 없음"으로 끝나거나 상관없는 신청 방법을 10초 넘게 썼다(운영 이미지에서 6번 중 4번이 근거 없음).
공고마다 물을 값이 정해져 있으므로 금액은 지원 내용 구역의 문장을 그대로 옮기고, 기간은 공고 정형 정보로 답한다.
금액을 해석하거나 계산하지 않는다. 맞는 문장이 없으면 없다고 말한다.
신청 방법과 제출 서류도 같은 방식으로 원문을 옮긴다(2026-12-27). 신청 방법은 9B가 15~19초 걸렸고, 제출 서류는 세 번 모두 근거 없음이었다.
서류는 이름이 둘 이상 적힌 목록만 옮긴다. 목록이 길면 자르고 '…'로 표시한다(빠진 서류가 있을 수 있어 답 끝에서 원문 확인을 안내한다).
"""
from __future__ import annotations

import re

_VALUE = r"\d[\d,.]*\s*(?:조|억|천만|백만|십만|천|백|만)?\s*(?:\d[\d,]*\s*(?:천만|백만|천|만))?\s*원"
_MONEY = re.compile(_VALUE)
_RATE = re.compile(r"\d+(?:\.\d+)?\s*%")
_SUPPORT = re.compile(r"최대|한도|이내|지원|보조|지급|사업화\s*자금|상금|융자|대출|보증|정액")
_LIMIT = re.compile(r"최대|한도|이내|까지|당\s*(?:연간\s*|월\s*|최대\s*)?\d")
# 지원금이 아닌 금액: 자격 기준(매출·자산), 신청자가 내는 돈(자부담·임대료), 전체 예산. 금액 바로 앞뒤에 있을 때만 본다
_NOT_SUPPORT = re.compile(r"매출|실적|자산|자본금|소득|수출\s*(?:실적|액)|투자\s*유치|자부담|(?:자기|본인|기업|업체)\s*부담|부담금|참가비|수수료\s*[:：]|보증금|"
                          r"임대료|임차료|관리비|입주료|벌금|과태료|위약|환수|환급|인지세|총\s*(?:사업비|예산|규모)|사업\s*예산|전체\s*(?:예산|규모)|예산\s*(?:액|규모)?\s*[:：]|"
                          r"시가|거래액|부가세|이용료|사용료|체납")
_TOTAL = re.compile(r"(?:지원|융자|보증|사업|모집)\s*규모\s*[:：)]")  # "지원규모 : 25억원"은 한 곳이 받는 금액이 아니다
_SECTIONS = ("support_details", "att_benefit", "title_body", "title_summary")
_SEGMENT = re.compile(r"\n+|(?<=[.!?。])\s+|(?<=다\.)\s*|\s+(?=[○◦•□■▶☞※●▪◆ㅇ])")
_MARKUP = re.compile(r"<br\s*/?>|\\?\||\\(?=[*~|])|^[\s#*\-·○◦•□■▶☞※●▪◆ㅇ❍]+")
WIDTH = 160

# --- 신청 방법 ---
_ASK_METHOD = re.compile(r"신청\s*방법|접수\s*(?:방법|처)|제출\s*(?:방법|처)|어떻게\s*(?:신청|접수)|어디(?:서|로|에)?\s*(?:에|서)?\s*(?:신청|접수|제출)")
_CHANNEL = re.compile(r"온라인|이메일|e-?mail|우편|방문|팩스|누리집|홈페이지|시스템|https?://|www\.|@", re.I)
_METHOD_HEAD = re.compile(r"(?:신청|접수|제출)\s*(?:방법|처)|신청\s*[:：]|접수\s*[:：]")
METHOD_WIDTH = 260

# --- 제출 서류 ---
_ASK_DOCS = re.compile(r"서류(?!\s*(?:심사|평가|전형|통과))")
# 제목으로 쓰인 말만 본다: 뒤에 바로 목록·쌍점이 오거나 줄이 끝난다('제출서류는 반환하지 않음', '신청서류 접수 → 심사'는 아니다)
_DOCS_HEAD = re.compile(r"(?:제출|구비|신청|필요|필수|준비)\s*서류\s*(?:목록|내역|안내|일체)?\s*(?=$|[:：>)\]】]|[①❶1]|[(（](?!서식))")
_DOCS_NOT_APPLY = re.compile(r"정산|지급\s*(?:신청|요청|청구)|청구|결과\s*보고|완료\s*보고|협약|선정\s*(?:후|된|기업)|가점|우대|환급|사후|변경\s*신청")  # 신청할 때 내는 서류가 아니다
_DOCS_END = re.compile(r"처리\s*(?:절차|기관)|유의\s*사항|문의|(?:신청|접수|제출|선정|심사|평가)\s*(?:방법|기간|절차|기준|처)|지원\s*(?:내용|금액|대상|조건)|가점|우대|공고\s*(?:내용|문)|^\[?붙임|평가|심사|반환|수수료|담당\s*공무원|귀하|^\[?(?:별지\s*)?서식\s*\d+\]?$")
_DOCS_SENT = re.compile(r"제출|첨부|구비|각?\s*\d\s*부")  # 제목 없이 한 줄에 '신청서, 사업자등록증 사본을 이메일로 제출'
_DOCS_SENT_SECTIONS = ("att_method", "apply_method", "title_body", "title_summary")
_DOC_NAME = re.compile(r"신청서|계획서|소개서|등록증|확인서|증명서|증명원|동의서|서약서|확약서|등본|초본|명부|재무제표|통장\s*사본|견적서|명세서|추천서|계약서|인증서|등기부|포트폴리오")
DOCS_WIDTH = 320

_ASK_AMOUNT = re.compile(r"지원\s*(?:금액|금|규모|한도)|보조금|얼마|금액")
_ASK_OTHER = re.compile(r"비교|차이|공통점|대조|지원\s*(?:내용|항목|범위)|(?:무엇|뭘|뭐|무얼)|혜택|지급\s*(?:일|시기|방식|방법|절차)|입금|"
                        r"언제\s*(?:쯤\s*)?(?:나오|나와|받|주|줘|들어)")
# 서류·방법에 붙은 더 깊은 물음(쓰는 법, 발급, 면제, 온라인만 되는지)은 모델이 읽고 답한다
_ASK_DETAIL = re.compile(r"양식|서식|작성|쓰는\s*(?:법|방법)|발급|면제|생략|대신|대체|안\s*내도|온라인(?:으로)?\s*(?:신청|접수)?\s*(?:도|만)?\s*(?:가능|돼|되)")
_DOCS_WHAT = re.compile(r"서류(?:가|는|은|로|로는)?\s*(?:뭐|뭘|무엇|무얼|어떤\s*거|어떤\s*게)\S*")  # '서류가 뭐야'는 서류를 묻는 말이다
_FIND_PART = re.compile(r"^.{0,60}?(?:찾아\s*(?:주고|주시고|보고|서|줘|주세요)|찾고|추천\s*(?:해\s*(?:주고|주시고|줘|주세요)|하고)|골라\s*(?:주고|줘|주세요))"
                        r"\s*[,.]?\s*(?:그리고\s*)?")

# 지목한 공고가 무엇을 주는지 묻는 말투(2026-12-28 팀장 요청). '받을 수 있'이 자격 질문으로 잡혀 판정만 답하던 것을 지원 내용으로 보낸다.
# 공고를 지목했을 때만 쓴다(지목이 없으면 지원사업을 찾는 말이다)
SUPPORT_ASK = re.compile(r"(?:어떤|무슨|어떠한)\s*(?:지원|도움)(?!\s*(?:사업|대상|자격|조건|요건|서류|기업))(?:을|를|이|은|들을?)?\s*"
                         r"(?:(?:받을|얻을)\s*수\s*있\S*|받\S*|(?:해\s*)?(?:주|줘)\S*|있\S*|되\S*|돼\S*)?|"
                         r"(?:뭘|뭐를?|무엇을?|무얼)\s*(?:지원\s*)?(?:받을|얻을)\s*수\s*있\S*")


def _clean(text: str) -> str:
    prev = None
    t = re.sub(r"\s+", " ", text or "").strip()
    while prev != t:  # 겹친 표 기호·글머리표
        prev, t = t, re.sub(r"\s+", " ", _MARKUP.sub(" ", t)).strip()
    return t


def _money_at(segment: str) -> tuple[int, re.Match] | None:
    """문장 안에서 지원 금액으로 볼 수 있는 첫 자리. (0=원 단위, 1=비율)"""
    if not _SUPPORT.search(segment):
        return None
    for tier, pat in ((0, _MONEY), (1, _RATE)):
        for m in pat.finditer(segment):
            before = segment[max(0, m.start() - 18):m.start()]
            if _NOT_SUPPORT.search(before + segment[m.start():m.end() + 6]):
                continue
            if _TOTAL.search(before) and not _LIMIT.search(segment):
                continue
            return tier, m
    return None


def amount_excerpt(chunks: list[dict]) -> tuple[str, dict] | None:
    """공고 한 건의 청크에서 지원 금액이 적힌 문장 하나를 원문 그대로 고른다. (문장, 청크). 원 단위 > 비율, 지원 내용 구역 > 본문·요약."""
    best = None
    for order, c in enumerate(chunks):
        sec = c["section"].split("@")[0]
        if sec not in _SECTIONS:
            continue
        for i, raw in enumerate(_SEGMENT.split(c.get("text") or "")):
            seg = _clean(raw)
            hit = _money_at(seg)
            if hit is None:
                continue
            tier, m = hit
            key = (tier, _SECTIONS.index(sec), not _LIMIT.search(seg), order, i)
            if best is None or key < best[0]:
                start = max(0, m.start() - WIDTH // 2) if len(seg) > WIDTH else 0
                cut = seg[start:start + WIDTH]
                best = (key, ("…" if start else "") + cut + ("…" if start + WIDTH < len(seg) else ""), c)
    return best and (best[1], best[2])


def _lines(text: str) -> list[str]:
    return [x for x in (_clean(re.sub(r"\|(?:\s*:?-{3,}:?\s*\|)+|=== p\.\d+ ===", " ", raw)) for raw in re.split(r"\n+|<br\s*/?>", text or "")) if x]


def _cut(parts: list[str], width: int) -> str:
    text = " / ".join(parts)
    return text if len(text) <= width else text[:width].rstrip(" /") + "…"


def method_excerpt(chunks: list[dict]) -> tuple[str, dict] | None:
    """공고 한 건의 신청 방법 원문. 신청 방법 칸을 먼저 쓰고, 없거나 '공고문 참조'뿐이면 첨부의 신청 방법 줄부터 옮긴다."""
    for c in chunks:
        if c["section"].split("@")[0] == "apply_method" and _CHANNEL.search(c.get("text") or ""):
            return _cut(_lines(c["text"]), METHOD_WIDTH), c
    for c in chunks:
        if c["section"].split("@")[0] != "att_method":
            continue
        lines = _lines(c.get("text") or "")
        for i, line in enumerate(lines):
            if _METHOD_HEAD.search(line) and _CHANNEL.search(" ".join(lines[i:i + 3])):
                return _cut(lines[i:i + 4], METHOD_WIDTH), c
    return None


def rank_documents(chunks: list[dict]) -> list[dict]:
    """제출 서류 구역 가운데 신청 때 내는 서류 이름이 많은 순. 서류 이름이 하나도 없는 구역은 뺀다. 정산·협약 때 내는 서류는 뒤로 보낸다."""
    def key(c: dict) -> tuple[bool, int]:
        text = c.get("text") or ""
        return bool(_DOCS_NOT_APPLY.search(" ".join(_lines(text)[:2]))), -len({re.sub(r"\s", "", x) for x in _DOC_NAME.findall(text)})
    return sorted((c for c in chunks if key(c)[1]), key=key)


def apply_documents(chunks: list[dict]) -> list[dict]:
    """신청할 때 내는 서류 구역만(정산·협약 때 내는 구역은 뺀다). 같은 글을 HWP·PDF로 함께 올린 공고는 하나만 남긴다."""
    seen: set[str] = set()
    out = []
    for c in rank_documents([c for c in chunks if c["section"].startswith("att_documents")]):
        text = re.sub(r"\s+", "", c.get("text") or "")
        if text in seen or _DOCS_NOT_APPLY.search(" ".join(_lines(c.get("text") or "")[:2])):
            continue
        seen.add(text)
        out.append(c)
    return out


# 선정되거나 사업이 끝난 뒤에 내는 일이 많은 서류. 모델이 신청 서류와 한 목록에 섞어 적는다(2027-01-02)
_LATER_FORM = re.compile(r"[가-힣]{0,8}\s?지급\s*(?:신청|요청|청구)서|[가-힣]{0,6}정산(?:서|\s?보고서)|(?:결과|완료|실적)\s?보고서|이체\s?확인증")
_APPLY_FORM = re.compile(r"계획서|(?<!지급)(?<!지급 )신청서")
_ASKS_LATER = re.compile(r"정산|보고서|지급|청구|협약|선정\s*(?:되|된|돼|후|뒤)|합격|끝나|종료|완료|나중")


def later_doc_names(question: str, answer: str) -> list[str]:
    """제출 서류를 물은 답에 신청 서류와 나란히 적힌, 나중에 내는 서류 이름(최대 3개). 그런 서류를 물었으면 빈 목록."""
    if _ASKS_LATER.search(question or "") or not _APPLY_FORM.search(answer or ""):
        return []
    return list(dict.fromkeys(re.sub(r"\s+", " ", m).strip() for m in _LATER_FORM.findall(answer)))[:3]


def documents_excerpt(chunks: list[dict]) -> tuple[str, dict] | None:
    """공고 한 건에서 '제출서류' 같은 제목 뒤에 서류 이름이 둘 이상 이어지는 부분을 원문 그대로 고른다. 이름이 가장 많은 곳을 쓴다.
    그런 제목이 없으면 신청 방법·본문 구역에서 서류 이름이 둘 이상인 제출 문장 하나를 쓴다."""
    best = None
    for order, c in enumerate(chunks):
        lines = _lines(c.get("text") or "")
        for i, line in enumerate(lines):
            m = _DOCS_HEAD.search(line)
            if not m:
                continue
            if _DOCS_NOT_APPLY.search(" ".join(lines[max(0, i - 1):i + 1])):
                continue
            rest = lines[i + 1:i + 13]
            end = next((k for k, x in enumerate(rest) if _DOCS_END.search(x)), len(rest))
            text = _cut([line[m.start():], *rest[:end]], DOCS_WIDTH)
            names = len({re.sub(r"\s", "", x) for x in _DOC_NAME.findall(text)})
            if names >= 2 and (best is None or (-names, order, i) < best[0]):
                best = ((-names, order, i), text, c)
    if best is None:
        for order, c in enumerate(chunks):
            if c["section"].split("@")[0] not in _DOCS_SENT_SECTIONS:
                continue
            for i, line in enumerate(_lines(c.get("text") or "")):
                if re.match(r"\d+\s*[.)]|[②-⑳❷-❿]", line):  # 목록의 중간 한 줄은 서류 전부로 보일 수 있다
                    continue
                names = len({re.sub(r"\s", "", x) for x in _DOC_NAME.findall(line)})
                if names >= 2 and _DOCS_SENT.search(line) and not _DOCS_NOT_APPLY.search(line) and (best is None or (-names, order, i) < best[0]):
                    best = ((-names, order, i), _cut([line], DOCS_WIDTH), c)
    return best and (best[1], best[2])


FORM_FILES_MAX = 4


def form_files_text(names: list[str]) -> str:
    """신청 양식 파일 이름을 한 줄로. 대괄호는 인용 표시([공고#구역])로 읽힐 수 있어 소괄호로 바꾼다."""
    shown = []
    for n in names[:FORM_FILES_MAX]:
        stem, dot, ext = re.sub(r"\s+", " ", n.replace("+", " ").translate(str.maketrans("[]", "()"))).strip().rpartition(".")
        stem, ext = (stem, dot + ext) if dot and len(ext) <= 5 else (stem + dot + ext, "")
        shown.append((stem if len(stem) <= 70 else stem[:70] + "…") + ext)
    more = len(names) - len(shown)
    return ", ".join(shown) + (f" 외 {more}개" if more > 0 else "")


def content_question(question: str) -> str:
    """'내 조건으로 신청 가능한 공고 찾아주고 제출 서류도 알려줘' → '제출 서류도 알려줘'. 공고 찾기는 앞 단계가 끝냈으므로
    원문 검색과 답변에는 내용을 묻는 부분만 쓴다. 나눌 수 없으면 그대로."""
    q = question or ""
    m = _FIND_PART.match(q)
    rest = q[m.end():].strip() if m else ""
    return rest if len(rest) >= 5 else q


def brief_kinds(question: str) -> list[str] | None:
    """금액·신청 기간·신청 방법·제출 서류만 물었으면 그 항목(amount·period·method·documents), 다른 내용이 섞이면 None(모델이 원문을 읽고 답한다)."""
    from .notice_qa import answer_requirements, detect_intents, meta_kinds, other_period

    q = _DOCS_WHAT.sub("서류", question or "")
    if _ASK_OTHER.search(q) or _ASK_DETAIL.search(q):
        return None
    q = content_question(q)  # 공고 찾는 말("신청 가능한 공고 찾아주고")은 내용 질문으로 세지 않는다
    if other_period(q):
        return None
    kinds = (["amount"] if _ASK_AMOUNT.search(q) else []) + (["period"] if "deadline" in meta_kinds(q) else [])
    kinds += (["method"] if _ASK_METHOD.search(q) else []) + (["documents"] if _ASK_DOCS.search(q) else [])
    if not kinds or set(meta_kinds(q)) - {"deadline"}:
        return None
    more = ({"apply_method", "documents"} if "method" in kinds else set()) | ({"documents"} if "documents" in kinds else set())
    if set(detect_intents(q)) - {"benefit", "period", "target"} - more:
        return None
    if set(answer_requirements(q)) - {"benefit", "amount_limit", "period", "target", "eligibility_context"} - more:
        return None
    return kinds
