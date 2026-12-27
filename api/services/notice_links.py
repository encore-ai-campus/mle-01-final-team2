"""공고 사이의 연결: 통합공고 사업(WBS F6.3)과 정정·연장·재공고·추가 모집(F6.4). 공고 상세(N-04 관련 공고)가 쓴다.

포털은 '이 공고가 저 공고를 고친 것'이라는 정보를 주지 않는다. 그래서 데이터에 적힌 것만 쓰고, 어떻게 알았는지 화면에 함께 적는다.
- 통합공고 사업: K-Startup이 직접 준 값(통합공고 여부 intg_pbanc_yn=Y와 사업 이름 intg_pbanc_biz_nm)이 같은 공고.
- 통합 공고: 제목에 '통합 공고'라고 적힌 공고. 세부사업 공고가 제목 괄호에 그 통합 공고 이름을 그대로 적었고 기관이 같으면 둘을 잇는다
  (예: '제조 DX멘토단 활용지원(2026년 스마트 제조혁신 지원사업 통합 공고)'). 그 밖의 세부사업 목록은 데이터에 없어 원문을 보라고만 알린다.
- 앞뒤 공고: 같은 포털·같은 기관이고, 표시(정정·변경·수정·연장·재공고·추가 모집)만 빼면 제목이 같으며(연도·차수가 다르면 다른 공고다),
  더 늦게 나온 쪽 제목에 그 표시가 있을 때만 바로 앞 공고와 잇는다. 1년 넘게 떨어졌거나 같은 표시가 되풀이된 공고(정정은 예외)는 잇지 않는다.
그 밖에 이름이 비슷한 묶음(related_group_id)은 연결이 아니라 '비슷한 이름의 공고'로만 보인다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date

MAX_GAP_DAYS = 365
UMBRELLA = re.compile(r"통합\s*(?:모집\s*)?공고")
# (종류, 제목에서 찾는 모양). 위에서부터 먼저 맞는 것을 쓴다. '변경 신청'·'유효기간 연장신청'처럼 신청 내용을 뜻하는 말은 맞지 않게 한다
MARKS = (
    ("CORRECTED", re.compile(r"(?:정정|변경|수정)\s*(?:\([^)]*\)\s*)?재?공고|[(\[]\s*(?:정정|변경|수정)|공고\s*(?:정정|변경|수정)")),
    ("EXTENDED", re.compile(r"연장\s*(?:재?공고|모집)|모집\s*(?:기간\s*)?연장(?!\s*신청)|[(\[]\s*(?:기간\s*)?연장\s*[)\]]")),
    ("REPOSTED", re.compile(r"재공고|재모집")),
    ("ADDITIONAL", re.compile(r"추가\s*(?:모집|공고)|모집\s*추가|[(\[]\s*추가\s*[)\]]")),
)
_STRIP = re.compile(r"[(\[]\s*(?:추가|재)\s*모집\s*[)\]]|정정|변경|수정|기간\s*연장|연장|재(?=공고|모집)|추가|공고|[(\[]\s*[)\]]")


def mark_of(title: str | None) -> str | None:
    """제목에 적힌 표시의 종류. 없으면 None."""
    return next((kind for kind, rx in MARKS if rx.search(title or "")), None)


def base_title(title: str | None) -> str:
    """표시를 뺀 제목 열쇠. 연도·차수·지역은 그대로 남긴다."""
    from tools.graphrag.duplicates import title_key

    return title_key(_STRIP.sub("", title or ""))


def _when(n: dict) -> str:
    return (n.get("published_at") or n.get("application_start") or "")[:10]


def _order(n: dict) -> tuple[str, int, str]:
    m = re.search(r"(\d+)$", n["notice_id"])
    return (_when(n), int(m.group(1)) if m else -1, n["notice_id"])


def _gap(a: dict, b: dict) -> int | None:
    try:
        return (date.fromisoformat(_when(b)) - date.fromisoformat(_when(a))).days
    except ValueError:
        return None


def revision_pairs(notices: Iterable[dict], org_key: Callable[[str], str], skip: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """(앞 공고 ID, 뒤 공고 ID, 종류) 목록. skip(중복 등록: 다른 ID → 남길 ID)으로 이미 같은 공고라고 아는 쌍은 뺀다."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for n in notices:
        org, base = org_key(n.get("org") or ""), base_title(n.get("title"))
        if org and len(base) >= 6 and _when(n):  # 기관·시기를 모르거나 제목이 너무 짧으면 잇지 않는다
            groups[(n.get("source"), org, base)].append(n)
    skip = skip or {}
    out = []
    for ns in groups.values():
        ns.sort(key=_order)
        for a, b in zip(ns, ns[1:]):
            kind, gap = mark_of(b.get("title")), _gap(a, b)
            if kind and kind == mark_of(a.get("title")) and kind != "CORRECTED":
                continue  # 추가 모집 → 추가 모집처럼 같은 표시가 되풀이되면 서로 다른 모집일 수 있다. 정정만 거듭될 수 있다
            if kind and gap is not None and gap <= MAX_GAP_DAYS and skip.get(a["notice_id"]) != b["notice_id"] and skip.get(b["notice_id"]) != a["notice_id"]:
                out.append((a["notice_id"], b["notice_id"], kind))
    return out


def umbrella_parents(notices: Iterable[dict], org_key: Callable[[str], str]) -> dict[str, str]:
    """세부사업 공고 ID → 제목 괄호에 이름이 적힌 통합 공고 ID. 같은 이름의 통합 공고가 여럿이면 가장 늦게 나온 것."""
    from tools.graphrag.duplicates import title_key

    ns = [n for n in notices if UMBRELLA.search(n.get("title") or "")]
    heads: dict[tuple[str, str], dict] = {}
    for n in sorted(ns, key=_order):
        heads[(org_key(n.get("org") or ""), title_key(n["title"]))] = n
    out = {}
    for n in ns:
        for inner in re.findall(r"\(([^()]*)\)\s*$", n["title"]):
            head = heads.get((org_key(n.get("org") or ""), title_key(inner))) if UMBRELLA.search(inner) else None
            if head and head["notice_id"] != n["notice_id"]:
                out[n["notice_id"]] = head["notice_id"]
    return out


class NoticeLinks:
    """공고 전체에서 한 번 만들어 두는 색인."""

    def __init__(self, notices: list[dict], raw: dict[str, dict], org_key: Callable[[str], str], duplicate_of: dict[str, str] | None = None):
        self.raw, self.duplicate_of = raw, duplicate_of or {}
        self.previous: dict[str, tuple[str, str]] = {}
        self.following: dict[str, tuple[str, str]] = {}
        for a, b, kind in revision_pairs(notices, org_key, self.duplicate_of):
            self.previous[b] = (a, kind)
            self.following[a] = (b, kind)
        self.parent = umbrella_parents(notices, org_key)
        self.children: dict[str, list[str]] = defaultdict(list)
        for child, head in self.parent.items():
            self.children[head].append(child)
        self.programs: dict[str, list[str]] = defaultdict(list)
        for n in notices:
            if p := self.program_of(n["notice_id"]):
                self.programs[p].append(n["notice_id"])

    def program_of(self, notice_id: str) -> str | None:
        r = self.raw.get(notice_id) or {}
        return (r.get("program_name") or None) if r.get("is_integrated") is True else None
