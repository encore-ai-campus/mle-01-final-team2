"""질문에 적힌 공고 이름을 알아본다(2026-12-31).

이름을 정확히 말해도 전체 공고에서 검색해, 답변 모델이 받는 구역 8개 중 그 공고 것은 평균 2.5개뿐이었다(30문항 중 22개가 "확인되지 않았습니다").
모집 중인 공고 하나로 정해질 때만 그 공고를 고른 것으로 본다. 이름이 같은 공고가 여럿이거나 두 공고를 말하면 고르지 않는다.
비슷한 이름을 추측하지 않는다: 이름 그대로, 또는 앞의 [지역]·끝의 '모집 공고'만 뺀 이름이어야 한다.
줄여 부른 이름("관악구 중소기업육성기금", 2027-01-02)은 그 낱말이 차례대로 든 모집 중인 공고가 하나뿐일 때만 알아본다(_short).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable

MIN_LEN = 10  # 띄어쓰기·기호를 뺀 글자 수. 이보다 짧은 이름("입주기업 모집")은 여러 공고에 쓰이는 말이다
_HEAD = re.compile(r"^\s*\[(?P<tag>[^\]]{1,40})\]\s*")
_TAIL = re.compile(r"\s*(?:(?:참여|참가|수혜|지원|입주)\s*기업\s*)?(?:추가\s*)?(?:모집\s*)?(?:(?:변경|수정|정정|연장|추가|재)\s*)?(?:신청\s*[ㆍ·/]?\s*접수\s*)?(?:공고|안내)\s*$")
# 공고를 찾는 말. '서류가 있나요', '알 수 있을까요'는 내용을 묻는 말이다
_LISTING = re.compile(r"찾아|추천|검색|비슷한|목록|(?:공고|사업|지원금?|거|것|곳|데)\S{0,2}\s*(?:또\s*|더\s*|뭐가?\s*)*(?:있|없)|(?:어떤|다른|같은)\s*(?:게|것|공고|사업)")
_OTHERS = re.compile(r"비슷한|말고\s*다른\s*(?:공고|사업|지원)")  # 그 공고가 아니라 다른 공고를 찾는 말
_NEXT_ROUND = re.compile(r"\s*[(\[]?\s*제?\s*\d+\s*(?:차|기)(?![가-힣])")
_SIDO = {
    "서울": "서울", "부산": "부산", "대구": "대구", "인천": "인천", "대전": "대전", "울산": "울산", "세종": "세종", "경기": "경기", "강원": "강원",
    "충북": "충북|충청북도", "충남": "충남|충청남도", "전북": "전북|전라북도", "경북": "경북|경상북도", "경남": "경남|경상남도", "제주": "제주",
    "전남광주": "전남|전라남도|광주",  # 전남광주통합특별시
}
_OPEN_Q, _CLOSE_Q = "‘'“\"「『<《〈[(", "’'”\"」』>》〉])"
# 이름 앞의 "○○에서 신청받는". 여기 있는 '접수'·'신청'을 묻는 말로 읽지 않게 이름과 함께 지운다
_ISSUER = re.compile(r"(?:^|(?<=[,.?!]\s)|(?<=\s))(?P<org>(?:[^\s,.?!]+\s){0,2}[^\s,.?!]+?)(?:에서|이|가|의)\s*(?:지금\s*|현재\s*)?"
                     r"(?:(?:신청|접수|모집|공고|주관|운영|시행|진행|추진)\S{0,2}?\s*){0,2}(?:받고\s*있는|받는|하고\s*있는|하는|중인|한|낸|올린)\s*$")
_SELF = re.compile(r"(?:^|\s)(?:나|내|저|제|우리|저희)(?:는|가|도|희)?(?:\s|$)|회사|가게")
_REST_WORDS = re.compile(r"\s*(?:(?:참여|참가|수혜|입주)\s*기업\s*)?(?:모집\s*)?(?:공고문?|지원\s*사업|사업)(?=$|[^가-힣]|은|는|이|가|을|를|에|의|도|과|와|로)")
_PARTICLE = re.compile(r"^(은|이|을|과|으로)(?=\s|[,.?!]|$)")
_PARTICLE_TO = {"은": "는", "이": "가", "을": "를", "과": "와", "으로": "로"}


def _fold(text: str) -> tuple[str, list[int]]:
    """글자·숫자만 남긴 글과, 그 글자가 원래 글의 몇 번째였는지."""
    out, at = [], []
    for i, ch in enumerate(text or ""):
        for c in unicodedata.normalize("NFKC", ch).lower():
            if c.isalnum():
                out.append(c)
                at.append(i)
    return "".join(out), at


def _sidos(text: str) -> set[str]:
    return {name for name, pat in _SIDO.items() if re.search(pat, text or "")}


def _forms(title: str) -> dict[str, bool]:
    """이름을 부르는 꼴 → 앞의 [지역]을 뺀 꼴인가."""
    bare = _HEAD.sub("", title)
    out: dict[str, bool] = {}
    for text, cut in ((title, False), (_TAIL.sub("", title), False), (bare, bare != title), (_TAIL.sub("", bare), bare != title)):
        key = _fold(text)[0]
        if len(key) >= MIN_LEN:
            out.setdefault(key, cut)
    return out


# --- 줄여 부른 이름 ---
SHORT_MIN = 7    # 이름에서 그대로 쓴 낱말(흔한 말 제외)의 글자 수 합
SHORT_ALL = 8    # 마감된 공고까지 봐서 그 낱말이 다 든 이름이 이보다 많으면 사업 이름이 아니라 흔한 말이다
# 이름에 늘 나오거나 묻는 말로도 쓰여, 어느 공고인지 가리지 못하는 낱말
_COMMON = re.compile(r"(?:\d{2,4}년도?|상반기|하반기|공고문?|모집|지원|지원사업|사업|참여|참가|기업|참여기업|참가기업|입주기업|업체|신청|접수|선정|계획|안내|추가|변경|수정|통합|신규|대상|자격|조건|"
                     r"기간|금액|규모|내용|방법|서류|융자|대출|자금|창업|입주|교육|평가|심사|기준|중소기업|소상공인|스타트업|프로그램|프로젝트|컨설팅|센터|서비스|제품|기술개발|연구개발)")
_JOSA = re.compile(r"(?:에서는|에서|으로|에는|이랑|이나|은|는|이|가|을|를|에|의|도|과|와|랑|로|요)$")
_PLACE = re.compile(r"[가-힣]{2,}(?:시|군|구|도)$")
_NUMBERED = re.compile(r"^(?:20)?[2-9]\d년도?$|^제?\d+(?:차|기|회)$")  # 연도·회차. "창업 2년"은 묻는 사람 사정이다
_ORG = re.compile(r"[가-힣]+(?:부|청|처|공사|공단|진흥원|연구원|재단|협회|도|시|군|구)$")  # 기관·지역 이름만 말한 것은 공고를 가리킨 말이 아니다
_LEAD = re.compile(r"(?:데|고|서|은|는|이|가|도|의|요|만|면|[,.?!:]|지금|혹시|그럼|그러면|저희|우리|근데|이번|올해)$")  # 이름 앞에 와도 이름의 일부가 아닌 말


def _bare(word: str, title: str) -> str:
    """조사를 뗀 낱말. 뗀 꼴이나 그대로가 이름에 있으면 그것, 없으면 빈 글자."""
    w = _fold(word)[0]
    cut = _JOSA.sub("", w)
    return next((x for x in (w, cut) if len(x) >= 2 and x in title), "")


class NoticeTitles:
    """notices(): (공고 id, 이름)들. is_open(id): 지금 모집 중인가."""

    def __init__(self, notices: Callable[[], Iterable[tuple[str, str]]], is_open: Callable[[str], bool]):
        self._notices, self._is_open = notices, is_open
        self._names: dict[str, str] = {}
        self._folded: dict[str, str] | None = None
        self._keys: dict[str, dict[str, tuple[bool, set[str], bool]]] | None = None

    def _index(self) -> dict[str, dict[str, tuple[bool, set[str], bool]]]:
        if self._keys is None:
            keys: dict[str, dict[str, tuple[bool, set[str], bool]]] = {}
            for nid, title in self._notices():
                title = title or ""
                head, full = _HEAD.match(title), _fold(title)[0]
                area = _sidos(head["tag"]) if head else set()
                for key, cut in _forms(title).items():
                    keys.setdefault(key, {})[nid] = (cut, area, key == full)
            self._keys = keys
        return self._keys

    def find(self, question: str) -> dict | None:
        """질문이 모집 중인 공고 하나의 이름을 말하면 {"notice_id", "question"(이름을 '이 공고'로 바꾼 질문)}. 아니면 None."""
        folded, at = _fold(question)
        if len(folded) < MIN_LEN:
            return None
        spans: list[tuple[int, int, str]] = []
        for key in sorted((k for k in self._index() if k in folded), key=len, reverse=True):
            start = folded.find(key)
            while start >= 0:
                end = start + len(key)
                first = at[start]
                clean = first == 0 or not question[first - 1].isalnum()
                if clean and all(end <= a or start >= b for a, b, _ in spans):
                    spans.append((start, end, key))
                start = folded.find(key, start + 1)
        if not spans:
            return self._short(question)
        if len({k for _, _, k in spans}) != 1:
            return None
        start, end, key = spans[0]
        left, right = at[start], at[end - 1] + 1
        if _NEXT_ROUND.match(question[right:]) or _OTHERS.search(question[:left] + " " + question[right:]):
            return None
        found, outside = self._index()[key], question[:left] + " " + question[right:]
        cands = {n: v for n, v in found.items() if self._is_open(n)}
        said = _sidos(outside)
        if said and any(cut for cut, _, _ in cands.values()):  # [지역]을 빼고 불렀으면, 질문에 나온 지역과 맞는 공고만
            cands = {n: v for n, v in cands.items() if not v[0] or not v[1] or v[1] & said}
        if len(cands) != 1:
            return None
        nid, (_, _, exact) = next(iter(cands.items()))
        if not exact and _LISTING.search(f"{question[:left]}이 공고{question[right:]}"):  # 줄여 부른 이름으로 공고를 찾는 말이면 검색에 맡긴다
            return None
        return {"notice_id": nid, "question": _replace(question, spans)}


    def _short(self, question: str) -> dict | None:
        """이름을 줄여 부른 질문. 낱말이 이름에 나온 차례대로 이어지고, 그런 모집 중인 공고가 하나뿐일 때만 고른다."""
        if _LISTING.search(question) or _OTHERS.search(question):
            return None
        words = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", question)]
        if self._folded is None:
            self._names = {nid: title or "" for nid, title in self._notices()}
            self._folded = {nid: _fold(title)[0] for nid, title in self._names.items()}
        found: dict[str, tuple[int, int, tuple[str, ...]]] = {}
        for nid, title in self._folded.items():
            if self._is_open(nid) and (hit := _run(words, title)):
                found[nid] = hit
        if not found:
            return None
        most = max(sum(map(len, v[2])) for v in found.values())
        best = {n: v for n, v in found.items() if sum(map(len, v[2])) == most}
        nid = next(iter(best)) if len(best) == 1 else self._same_program(list(best))
        if nid is None:
            return None
        first, last, used = best[nid]
        title = self._folded[nid]
        if any(v[1] < first or v[0] > last for v in found.values()):  # 다른 공고 이름도 함께 말했다
            return None
        same = [n for n, t in self._folded.items() if all(u in t for u in used)]
        if len(same) > SHORT_ALL:
            return None
        if not any(_PLACE.match(_bare(w, title)) or _sidos(w) for _, _, w in words) and len({self._area(n) for n in same}) > 1:
            return None  # "중소기업육성기금"처럼 여러 지역이 쓰는 이름인데 지역을 말하지 않았다
        for _, _, w in words:  # 이름에 없는 지역·연도·회차를 함께 말했으면 다른 공고다
            bare = _JOSA.sub("", _fold(w)[0])
            if (_PLACE.match(bare) or _NUMBERED.search(bare) or bare in _SIDO) and not _bare(w, title) and bare not in _NOT_PLACE:
                return None
        if first and not _LEAD.search(words[first - 1][2]):  # 바로 앞 낱말이 이름의 일부일 수 있다
            return None
        left, right = question[:words[first][0]], question[words[last][1]:]
        tail = _JOSA.search(_fold(words[last][2])[0]) if _bare(words[last][2], title) != _fold(words[last][2])[0] else None
        josa = _PARTICLE_TO.get(tail[0], tail[0]) if tail else ""
        right = re.sub(r"^\s*(?:(?:모집\s*)?공고|지원\s*사업|사업)(?=\s|$)", "", right)
        return {"notice_id": nid, "question": re.sub(r"\s+", " ", f"{left} 이 공고{josa}{right}").strip()}

    def _area(self, nid: str) -> tuple[str, ...]:
        """이름에 적힌 지역([서울], 관악구). 지역마다 따로 내는 사업인지 본다."""
        name = self._names[nid]
        head = _HEAD.match(name)
        return tuple(sorted(_sidos(head["tag"]) if head else ())) + tuple(w for w in re.findall(r"[가-힣]+", name) if len(w) <= 4 and _PLACE.match(w) and w not in _NOT_PLACE)

    def _same_program(self, ids: list[str]) -> str | None:
        """기업마당과 K-Startup에 지역 이름만 다르게 올라온 같은 공고면 첨부까지 읽는 기업마당 것."""
        names = {re.sub("|".join(_SIDO), "", self._folded[i]) for i in ids}
        biz = [i for i in ids if i.startswith("BIZINFO:")]
        return biz[0] if len(names) == 1 and len(ids) == 2 and len(biz) == 1 else None


_NOT_PLACE = {"한도", "정도", "제도", "년도", "연도", "필요시", "신청시", "지원도", "기업도", "경우", "연구", "요구", "친구", "누구", "역시", "다시", "혹시", "즉시", "수시", "상시", "몇시"}


def _run(words: list[tuple[int, int, str]], title: str) -> tuple[int, int, tuple[str, ...]] | None:
    """이름에 차례대로 나오는 가장 긴 낱말 줄의 (첫 낱말, 끝 낱말, 어느 공고인지 가리는 낱말들). 가리는 낱말이 모자라면 None."""
    best = None
    for i in range(len(words)):
        at, used, last = 0, [], None
        for j in range(i, len(words)):
            bare = _bare(words[j][2], title)
            where = title.find(bare, at) if bare else -1
            if where < 0:
                break
            at = where + len(bare)
            if not _COMMON.fullmatch(bare):
                used.append(bare)
                last = j
        if last is None:
            continue
        size = sum(map(len, used))
        if size >= SHORT_MIN and not all(_ORG.fullmatch(u) for u in used) and (best is None or size > sum(map(len, best[2]))):
            best = (i, last, tuple(used))
    return best


def _replace(question: str, spans: list[tuple[int, int, str]]) -> str:
    """이름(감싼 따옴표, 앞의 '○○에서 신청받는', 뒤에 남은 '모집 공고' 포함)을 '이 공고'로 바꾼다."""
    _, at = _fold(question)
    out, last = [], 0
    for start, end, _ in sorted(spans):
        left, right = at[start], at[end - 1] + 1
        while left > last and (question[left - 1] in _OPEN_Q or question[left - 1].isspace() and question[:left].rstrip()[-1:] in tuple(_OPEN_Q)):
            left -= 1
        while right < len(question) and question[right] in _CLOSE_Q:
            right += 1
        tag = re.search(r"\[[^\]]{1,40}\]\s*$", question[last:left])
        if tag:
            left = last + tag.start()
        tail = _REST_WORDS.match(question[right:])
        if tail:
            right += tail.end()
            while right < len(question) and question[right] in _CLOSE_Q:
                right += 1
        before = question[last:left]
        issuer = _ISSUER.search(before)
        if issuer and not _SELF.search(issuer["org"]):
            before = before[:issuer.start()]
        out += [before, "이 공고"]
        rest = question[right:]
        particle = _PARTICLE.match(rest)
        if particle:
            out.append(_PARTICLE_TO[particle[1]])
            right += particle.end()
        last = right
    text = "".join(out) + question[last:]
    return re.sub(r"\s+", " ", text).strip()
