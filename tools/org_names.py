#!/usr/bin/env python3
"""공고 명의의 기관 이름에서 직함을 떼어 낸다(사용자 결정 ORG-1, 2026-12-03, 팀 검토 전).

"인천테크노파크원장", "중소벤처기업부 장관", "서울특별시 서대문구청장"처럼 공고 끝 명의란이 기관 이름 칸에 들어오면
같은 기관이 다른 노드로 갈라진다. 직함은 기관의 다른 표기가 아니므로 기관 이름에서 떼어 직함 칸에만 둔다.
기관은 판정에 쓰이지 않는다(온톨로지 설계서 메타 층). 그래서 못 정하면 나누지 않고 원래 이름을 그대로 두는 쪽이 안전하다.

사람 검수 없이 자동으로, 이 순서로 정한다.
  1. 결과 표(`data/ref/org_title_table.json`)에 있으면 표대로. LLM으로 정한 것만 표에 남는다(같은 이름은 다시 묻지 않아 매번 같다).
  2. 행정기관장 고정 규칙: 구청장 → ○○구청, 시장 → ○○시, 군수 → ○○군, 도지사 → ○○도.
     앞부분이 지역 이름(지역 사전)으로 끝날 때만 쓴다("○○전통시장" 같은 이름을 자르지 않게).
  3. 그래프 대조: 정해진 직함으로 끝나고, 떼어 낸 앞부분이 이번에 들어온 다른 기관 이름과 같으면 나눈다.
     여러 방법이 맞으면 기관 이름이 긴 쪽("○○진흥원장" → "○○진흥원" + "장", 끝이 잘린 "○○진흥"이 있어도).
  4. LLM(기본 gpt-4.1-mini)에 3번 묻고 2번 이상 같은 답을 쓴다. 원문을 자르기만 했는지(글자 추가·수정 없음),
     꼬리가 직함인지 코드로 확인하고 아니면 버린다. 켤 때만 돈다(키가 없으면 건너뜀).
  5. 그래도 못 정하면 나누지 않는다.

근거: '~장'으로 끝나는 Aura 기관 78개 시험(2026-12-03, 3회). 이 순서로 gpt-4.1-mini 78/78(고정 20, 그래프 38, LLM 20), 글자 바꿈 0.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Callable, Iterable

REPO = Path(__file__).resolve().parents[1]
TABLE = REPO / "data" / "ref" / "org_title_table.json"
DEFAULT_MODEL = "gpt-4.1-mini"

# 행정기관장: (원문 끝, 기관 이름에 남길 끝 글자, 직함, 지역 이름이 끝나야 하는 글자)
ADMIN_HEADS = (("구청장", "구청", "구청장", "구"), ("시장", "시", "시장", "시"), ("군수", "군", "군수", "군"), ("도지사", "도", "도지사", "도"))
# 그래프 대조에 쓰는 직함(긴 것부터 시도할 필요는 없다. 맞는 방법 중 기관 이름이 긴 쪽을 고른다)
TITLES = ("장관", "차관", "대표이사", "대표", "이사장", "회장", "사장", "총장", "학장", "센터장", "원장", "청장", "처장",
          "본부장", "단장", "소장", "관장", "지사장", "부문장", "국장", "실장", "장")
_SPACE = re.compile(r"\s+")
_KEY_SEP = re.compile(r"[\s·ㆍ・‧]+")
_KEY_DROP = re.compile(r"\(주\)|주식회사|\(재\)|\(사\)|재단법인|사단법인|학교법인|사회복지법인")


def key(name: str) -> str:
    """비교 키: NFKC, 공백·가운뎃점, 법인 표기를 뺀다(graphrag.build.org_key와 같은 규칙)."""
    t = re.sub(r"\([A-Za-z][A-Za-z0-9&\-]{1,14}\)", "", unicodedata.normalize("NFKC", name or ""))  # 괄호 속 영문 약칭
    return _KEY_DROP.sub("", _KEY_SEP.sub("", t)).lower()


_LABEL = re.compile(r"^[^:：]{0,15}명\s*[:：]\s*")  # "공고 기업(기관)명 : ○○"처럼 원본에 남은 항목 이름표


def clean_name(raw: str | None) -> str | None:
    """원본 기관 이름의 겉모양만 고친다(2026-12-03): 앞의 항목 이름표, 이어진 공백, 같은 글자 두 번 반복("XX").
    글자를 새로 만들지 않고 지우기만 한다."""
    if not raw:
        return raw
    t = _LABEL.sub("", raw.strip())
    t = _SPACE.sub(" ", t).strip()
    s = _SPACE.sub("", t)
    if len(s) >= 8 and len(s) % 2 == 0 and s[: len(s) // 2] == s[len(s) // 2:]:
        front, _ = _cut(t, len(s) // 2)
        t = front
    return t or raw.strip()


def _cut(raw: str, n_tail: int) -> tuple[str, str]:
    """원문에서 공백을 뺀 끝 n_tail 글자를 떼어 (앞, 뒤)를 돌려준다. 앞의 띄어쓰기는 그대로 둔다."""
    seen, i = 0, len(raw)
    while i > 0 and seen < n_tail:
        i -= 1
        if not raw[i].isspace():
            seen += 1
    return raw[:i].rstrip(), raw[i:].strip()


# '장'으로 끝나지만 직함이 아니라 장소·시설 이름인 낱말(나라장터 이름으로 따로 확인하다 찾음, 2026-12-03)
PLACE_ENDINGS = ("공장", "공판장", "야영장", "농장", "목장", "매장", "경기장", "운동장", "주차장", "처리장", "정수장", "사업장",
                 "작업장", "현장", "극장", "매립장", "시험장", "훈련장", "연수장", "도축장", "선착장", "골프장", "수영장", "전통시장")


def _ends_with_title(raw: str) -> bool:
    s = _SPACE.sub("", raw)
    if s.endswith(PLACE_ENDINGS):
        return False
    return s.endswith(TITLES) or s.endswith(("군수", "도지사"))


def _is_region_path(place: str, region_names: set[str]) -> bool:
    """place가 지역 이름만 이어 붙인 것인가(예: 서울특별시+서대문구). '대한적십자사경상남도'는 아니다."""
    if not place:
        return True
    return any(place.startswith(r) and _is_region_path(place[len(r):], region_names) for r in region_names if r)


def split_admin_head(raw: str, region_names: set[str]) -> tuple[str, str] | None:
    """2단계 고정 규칙. 맞으면 (기관, 직함), 아니면 None."""
    s = _SPACE.sub("", unicodedata.normalize("NFKC", raw))
    for tail, keep, title, region_end in ADMIN_HEADS:
        if not s.endswith(tail) or len(s) <= len(tail):
            continue
        place = s[: -len(tail)] + region_end  # 예: 서울특별시서대문 + 구
        if not any(place.endswith(r) for r in region_names if r.endswith(region_end)):
            continue
        if not _is_region_path(place, region_names):
            continue  # 앞에 기관 이름이 있으면 지사(지점)일 수 있다: "대한적십자사 경상남도지사"
        front, _ = _cut(raw, len(tail) - len(keep))  # "서대문구청장"에서 "장"만 떼면 "서대문구청"
        return front, title
    return None


def split_by_known(raw: str, known_keys: set[str]) -> tuple[str, str] | None:
    """3단계 그래프 대조. 떼어 낸 앞부분의 비교 키가 다른 기관 이름에 있으면 (기관, 직함)."""
    k = key(raw)
    best = None
    for t in TITLES:
        if k.endswith(t) and len(k) > len(t) and k[: -len(t)] in known_keys:
            if best is None or len(t) < best:
                best = len(t)  # 직함이 짧을수록 기관 이름이 길다
    if best is None:
        return None
    return _cut(raw, best)


def _valid_llm(raw: str, out: dict) -> tuple[str, str] | None:
    org, title = out.get("org"), out.get("title")
    if not isinstance(org, str) or not org.strip() or not isinstance(title, str) or not title.strip():
        return None
    if _SPACE.sub("", org + title) != _SPACE.sub("", raw):
        return None  # 자르기만 해야 한다
    t = title.strip()
    if not re.fullmatch(r"[가-힣]{1,8}", t):
        return None  # 직함은 한글 한 낱말(기관 여러 개가 섞인 꼬리 등을 막는다)
    if not (t.endswith("장") or t.endswith(TITLES) or t in ("군수", "도지사")):
        return None
    return org.strip(), t


SYSTEM = """너는 공고를 낸 기관 이름 문자열을 '기관명'과 '직함'으로 나눈다.
입력은 공고 끝 명의란에서 온 문자열이다. 예: "○○시장", "○○진흥원장", "○○공사 사장", "○○센터장".
규칙:
- 원문 문자열을 한 곳에서 자르기만 한다. 글자를 더하거나 고치거나 줄이지 않는다(띄어쓰기·괄호·(재) 등도 그대로).
- org = 앞부분(기관 이름), title = 뒷부분(직함). org + title을 이으면(사이 공백 무시) 원문과 같아야 한다.
- 기관 이름은 기관을 가리키는 가장 자연스러운 이름으로 남긴다. 예: "○○진흥원장"은 org "○○진흥원", title "장". "○○구청장"은 org "○○구청", title "장".
- 직함이 없으면 title은 null, org는 원문 그대로.
JSON으로만 답한다: {"org": "...", "title": "..." 또는 null}"""


def openai_asker(model: str | None = None) -> Callable[[str], dict] | None:
    """OpenAI 키가 있으면 이름 하나를 묻는 함수, 없으면 None. 공개 공고의 기관 이름만 보낸다(사용자 정보 없음)."""
    if not os.environ.get("OPENAI_API_KEY") and os.environ.get("OPEN_API"):
        os.environ["OPENAI_API_KEY"] = os.environ["OPEN_API"]  # 팀 .env 이름
    if not os.environ.get("OPENAI_API_KEY"):
        return None
    from openai import OpenAI

    client = OpenAI(base_url=os.environ.get("OPENAI_BASE_URL") or None)
    model = model or os.environ.get("ORG_TITLE_MODEL", DEFAULT_MODEL)
    extra = {} if model.startswith("gpt-4") else {"reasoning_effort": "low"}

    def ask(name: str) -> dict:
        r = client.chat.completions.create(model=model, response_format={"type": "json_object"}, **extra,
                                           messages=[{"role": "system", "content": SYSTEM},
                                                     {"role": "user", "content": json.dumps({"name": name}, ensure_ascii=False)}])
        try:
            return json.loads(r.choices[0].message.content or "{}")
        except json.JSONDecodeError:
            return {}

    ask.model = model  # type: ignore[attr-defined]
    return ask


def split_by_llm(raw: str, ask: Callable[[str], dict], votes: int = 3) -> tuple[str, str] | None:
    """4단계. votes번 묻고 과반이 같은(비교 키 기준) 올바른 답이면 그 답."""
    return _llm_decision(raw, ask, votes)[0]


def _llm_decision(raw: str, ask: Callable[[str], dict], votes: int = 3) -> tuple[tuple[str, str] | None, bool]:
    """(분리 결과, 확정 여부). 통신·형식 오류와 표 부족은 '분리하지 않음'이라는 확정 답이 아니다."""
    answers = []
    no_title = 0
    for _ in range(votes):
        try:
            out = ask(raw) or {}
            v = _valid_llm(raw, out)
            if (out.get("title", "missing") is None and isinstance(out.get("org"), str)
                    and _SPACE.sub("", out["org"]) == _SPACE.sub("", raw)):
                no_title += 1
        except Exception:  # 네트워크 오류 등은 그 표만 버린다
            v = None
        if v:
            answers.append(v)
    if no_title * 2 > votes:
        return None, True
    if not answers:
        return None, False
    top, n = Counter(key(o) for o, _ in answers).most_common(1)[0]
    if n * 2 <= votes:
        return None, False
    return next(a for a in answers if key(a[0]) == top), True


def load_table(path: Path = TABLE) -> dict[str, dict]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")).get("entries", {})
    return {}


def save_table(entries: dict[str, dict], path: Path = TABLE) -> None:
    doc = {"description": "기관 이름 → (기관, 직함) LLM 결정 표(ORG-1). 같은 이름은 다시 묻지 않는다. org가 원문과 같고 title이 null이면 '나누지 않음'으로 정한 것",
           "entries": dict(sorted(entries.items()))}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


class OrgTitleSplitter:
    """이번 정리에 들어온 기관 이름 전체(known)와 지역 이름으로 직함을 뗀다. `split(raw)` → (기관, 직함 또는 None, 방법)."""

    def __init__(self, names: Iterable[str], region_names: Iterable[str], table: dict[str, dict] | None = None,
                 ask: Callable[[str], dict] | None = None):
        self.raw_names = {n.strip() for n in names if n and n.strip()}
        self.known = {key(n) for n in self.raw_names}
        self.regions = {r for r in region_names if r}
        self.table = dict(table or {})
        self.ask = ask
        self.new_entries: dict[str, dict] = {}
        self.stats: Counter = Counter()

    def split(self, raw: str | None) -> tuple[str | None, str | None, str]:
        if not raw or not raw.strip():
            return raw, None, "empty"
        raw = raw.strip()
        how = "none"
        res = None
        # 이전 표의 title=null은 통신 실패와 정상 '직함 없음'이 섞여 있다. 확정 표시가 없으면 재시도할 수 있게 한다.
        if raw in self.table and (self.table[raw].get("title")
                                  or self.table[raw].get("decision_status") == "confirmed_no_title"):
            e = self.table[raw]
            res, how = ((e["org"], e["title"]) if e.get("title") else None), "table"
        elif _ends_with_title(raw):
            res = split_admin_head(raw, self.regions)
            how = "admin"
            branch = not res and _SPACE.sub("", raw).endswith("도지사")  # 지역 이름만이 아니면 '○○ 경상남도지사'(지점)
            if not res and not branch:
                res, how = split_by_known(raw, self.known), "known"
            if not res and self.ask and not branch:  # 지점은 LLM에도 묻지 않는다
                res, confirmed = _llm_decision(raw, self.ask)
                how = "llm" if res else ("llm_no_title" if confirmed else "llm_undecided")
                if confirmed:
                    self.table[raw] = self.new_entries[raw] = {
                        "org": res[0] if res else raw, "title": res[1] if res else None,
                        "model": getattr(self.ask, "model", None), "decided": date.today().isoformat(),
                        "decision_status": "confirmed_split" if res else "confirmed_no_title"}
            if not res:
                how = how if how.startswith("llm_") else "unresolved"
        self.stats[how] += 1
        return (res[0], res[1], how) if res else (raw, None, how)
