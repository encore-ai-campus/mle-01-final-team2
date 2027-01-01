"""공고 목록·검색(N-01)과 상세(N-02)·비슷한 공고(N-04). 판정은 하지 않는다(판정은 E-01).

엔진(tools/graphrag/engine.py)이 읽어 둔 정리층 공고를 걸러서 페이지로 자르고, 상세는 원문 구역(청크)과
정리층 원본의 접수 시작일·연락처·첨부 상태를 붙인다. DB에는 접근하지 않는다.

검색어(q)는 낱말 AND: 띄어쓰기로 나눈 낱말이 제목·기관·분야(include_text면 신청 자격 요약까지) 어딘가에 모두 있어야 한다.
낱말은 띄어쓰기를 지운 글에서도 찾는다("청년창업" ↔ "청년 창업", "창업 청년" ↔ "청년창업").
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from ..schemas.notices import NoticeDetail, NoticeListResponse, NoticeSection, NoticeSummary

# latest = recent(웹 이름). amount=지원 금액 큰 순(어림값, 없는 공고는 뒤), organization=기관명 가나다순, title=공고명 가나다순,
# closing_last=마감 늦은 순. 모르는 값은 deadline으로
SORTS = ("deadline", "recent", "latest", "relevance", "amount", "organization", "title", "closing_last")
PROGRAM_LIMIT = 10  # 같은 통합공고 사업에서 보여 줄 모집 중 공고 수


# 정리층 원본에서 API가 실제로 쓰는 필드만 남긴다(공고 상세·운영 현황·알림). 원본 행 전체(본문·구조화 원문 등)를 들고 있으면
# 메모리를 150MB 넘게 더 써서 t3.small(2GB)이 스왑을 쓰고 응답이 수십 초 멈췄다(2026-12-05 운영 측정). 새 필드가 필요하면 여기에 더한다
RAW_FIELDS = ("application_start", "application_end", "period_status", "apply_url", "detail_url", "contact_text", "attachments",
              "title", "source_system", "org_names", "is_integrated", "program_name", "source_updated_at", "version")


def load_cleaned_raw() -> dict[str, dict]:
    """정리층 원본 공고(notices.jsonl)를 ID별로 읽는다. 엔진이 버린 필드(접수 시작일·연락처·첨부 상태)용. 없으면 빈 dict."""
    from tools.graphrag import cleaned

    if not cleaned.available():
        return {}
    return {r["notice_id"]: {k: r[k] for k in RAW_FIELDS if k in r} for r in cleaned.raw_rows()}  # 마감 보관 공고도 ID로 찾는다


def _norm(s: str | None) -> str:
    return (s or "").lower()


# ㈜·㈔·㈕는 한 글자 기호로 적힌 (주)·(사)·(유)다(2026-12-14 운영 점검: ㈜블루포인트파트너스가 맨 앞에 왔다)
_ORG_PREFIX = re.compile(r"^\s*[\(（\[]\s*(?:사|재|주|유|합|사단법인|재단법인|주식회사)\s*[\)）\]]\s*|^\s*[㈜㈔㈕]\s*|^\s*(?:사단법인|재단법인|주식회사)\s+")


def _org_key(org: str | None) -> str:
    """기관명 가나다순 열쇠. 앞의 (사)·(재)·(주)·사단법인 같은 법인 형태 표시는 빼고 비교한다."""
    return _ORG_PREFIX.sub("", org or "").strip()


def tokens(q: str | None) -> list[str]:
    """검색어 → 낱말(소문자, 중복 제거, 순서 유지)."""
    out: list[str] = []
    for t in re.split(r"\s+", _norm(q).strip()):
        if t and t not in out:
            out.append(t)
    return out


def _hit(tok: str, text: str) -> bool:
    return bool(text) and (tok in text or tok in text.replace(" ", ""))


class InvalidRegion(ValueError):
    pass


class NoticeService:
    def __init__(self, engine, raw: dict[str, dict] | None = None, today: str | None = None, raw_loader=None, documents=None):
        self._engine = engine  # 판정 서비스와 같은 엔진을 같이 쓴다(데이터를 두 번 읽지 않게)
        self._raw = raw        # 정리층 원본. None이면 처음 상세를 볼 때 읽는다
        self._raw_loader = raw_loader or load_cleaned_raw  # 운영에서는 dependencies.cleaned_raw(한 벌을 같이 쓴다)
        self._documents = documents  # () → {공고 ID: 첨부의 제출 서류 구역}. 검색·판정이 읽는 청크에는 없다(정리층 documents.jsonl)
        self._chunks = None    # 공고 ID → 원문 구역 목록. 처음 상세를 볼 때 만든다
        self._links = None     # 통합공고·앞뒤 공고 색인(notice_links.py). 처음 관련 공고를 볼 때 만든다
        self._groups = None    # related_group_id → 공고 목록. 처음 비슷한 공고를 볼 때 만든다
        self._elig = None      # 공고 ID → 신청 자격 요약(eligibility_api) 글. include_text 검색 때 만든다
        self._fixed_today = date.fromisoformat(today) if today is not None else None

    @property
    def _today(self) -> date:
        from tools.graphrag.clock import today_kst

        # 평가에서는 날짜를 명시해 고정할 수 있다. 서비스는 엔진과 같은 현재 날짜를 쓴다.
        return self._fixed_today or getattr(self._engine, "reference_date", None) or today_kst()

    @property
    def _rg(self):
        return getattr(self._engine, "rg", None)

    def _d_day(self, deadline: str | None) -> int | None:
        try:
            return (date.fromisoformat(deadline[:10]) - self._today).days if deadline else None
        except ValueError:
            return None

    def _summary(self, n: dict) -> NoticeSummary:
        """엔진 공고 dict → 명세 이름의 카드 1장."""
        scope, label, sidos = (None, None, [])
        if self._rg is not None:
            from tools.graphrag.region_filter import region_label

            scope, label, sidos = region_label(n, self._rg)
        return NoticeSummary(
            notice_id=n["notice_id"],
            source_system=n["source"],
            title=n["title"],
            organization=n.get("org"),
            category=n.get("category"),
            deadline=n.get("deadline"),
            is_open=self._engine.is_open(n),
            detail_url=n.get("detail_url"),
            fetched_at=n.get("fetched_at"),
            region_label=label,
            region_scope=scope,
            region_sido_ids=sidos,
            d_day=self._d_day(n.get("deadline")),
            related_group_id=n.get("related_group_id"),
            published_at=n.get("published_at"),
            target=n.get("target"),
            support_amount_max=n.get("support_amount_max"),
        )

    def _elig_text(self, notice_id: str) -> str:
        if self._elig is None:
            by: dict[str, list[str]] = defaultdict(list)
            for c in getattr(self._engine, "chunks", []):
                if c["section"] == "eligibility_api":
                    by[c["notice_id"]].append(c["text"])
            self._elig = {k: _norm(" ".join(v)) for k, v in by.items()}
        return self._elig.get(notice_id, "")

    def _score(self, n: dict, toks: list[str], q_nospace: str, include_text: bool) -> int | None:
        """낱말이 모두 어딘가에 있으면 관련도 점수(제목 3·기관/분야 2·자격 요약 1, 붙여 쓴 검색어가 제목에 있으면 +3). 하나라도 없으면 None."""
        title = _norm(n.get("title"))
        meta = _norm(" ".join(str(n.get(k) or "") for k in ("org", "executor", "category", "category_mid")))
        score = 0
        for t in toks:
            if _hit(t, title):
                score += 3
            elif _hit(t, meta):
                score += 2
            elif include_text and _hit(t, self._elig_text(n["notice_id"])):
                score += 1
            else:
                return None
        if len(toks) > 1 and q_nospace in title.replace(" ", ""):
            score += 3
        return score

    def _in_region(self, rows, region: str | None) -> tuple:
        """그 시도에서 볼 수 있는 공고와 뺀 수. 모르는 지역 ID면 InvalidRegion."""
        if not region:
            return rows, 0
        from tools.graphrag.region_filter import is_other_region, sido_of

        if self._rg is None or (region not in self._rg.nodes and region != "REGION:NATIONWIDE"):
            raise InvalidRegion(region)
        sidos = sido_of(region, self._rg)
        kept = [n for n in rows if not is_other_region(n, sidos, self._rg)]
        return kept, len(rows) - len(kept)

    def list(self, q: str | None, source: str | None, include_closed: bool, page: int, size: int, region: str | None = None,
             deadline_within_days: int | None = None, sort: str = "deadline", include_text: bool = False) -> NoticeListResponse:
        rows = self._engine.notices

        if not include_closed:                                     # ① 마감 거르기
            rows = [n for n in rows if getattr(self._engine, "is_listed", self._engine.is_open)(n)]  # 같은 공고 중복 등록은 하나만
        if source:                                                 # ② 출처
            rows = [n for n in rows if n["source"] == source.upper()]
        rows, excluded = self._in_region(rows, region)             # ③ 지역: 그 시도 공고 + 전국·지역 모름 공고(결정 C-6 ②)
        if deadline_within_days is not None:                       # ④ 마감 임박: 오늘~N일 안에 마감
            rows = [n for n in rows if (d := self._d_day(n.get("deadline"))) is not None and 0 <= d <= deadline_within_days]
        scores: dict[str, int] = {}
        toks = tokens(q)
        if toks:                                                   # ⑤ 검색어(낱말 AND, 띄어쓰기 무시)
            q_nospace = "".join(toks)
            for n in rows:
                s = self._score(n, toks, q_nospace, include_text)
                if s is not None:
                    scores[n["notice_id"]] = s
            rows = [n for n in rows if n["notice_id"] in scores]

        # ⑥ 정렬. deadline: 마감일 있는 것 먼저(가까운 순), 없는 것은 뒤로. recent: 게시일(K-Startup은 접수 시작일, 둘 다 없으면 수집일) 최신 순.
        # relevance: 관련도 높은 순(검색어가 없으면 deadline과 같다). 같으면 앞 순서(마감 순)를 지킨다
        # 마감일 없는 공고끼리는 해가 지난 것을 뒤로(2027-01-02)
        from tools.graphrag.clock import past_year

        today = self._today
        by_deadline = sorted(rows, key=lambda n: (n.get("deadline") is None, n.get("deadline") or "",
                                                  past_year(n.get("title"), n.get("deadline"), today), n["notice_id"]))
        if sort in ("recent", "latest"):
            rows = sorted(by_deadline, key=lambda n: (n.get("published_at") or n.get("application_start") or n.get("fetched_at") or "")[:10],
                          reverse=True)
        elif sort == "relevance" and scores:
            rows = sorted(by_deadline, key=lambda n: -scores[n["notice_id"]])
        elif sort == "amount":    # 금액을 못 읽은 공고는 뒤로(그 안은 마감 순)
            rows = sorted(by_deadline, key=lambda n: -(n.get("support_amount_max") or 0))
        elif sort == "organization":  # 기관 모름은 뒤로
            rows = sorted(by_deadline, key=lambda n: (not n.get("org"), _org_key(n.get("org"))))
        elif sort == "title":
            rows = sorted(by_deadline, key=lambda n: _norm(n.get("title")))
        elif sort == "closing_last":  # 마감 늦은 순. 마감일 없는(상시) 공고는 뒤로
            dated = sorted((n for n in by_deadline if n.get("deadline")), key=lambda n: n["deadline"], reverse=True)
            rows = dated + [n for n in by_deadline if not n.get("deadline")]
        else:
            rows = by_deadline

        start = (page - 1) * size                                  # ⑦ 페이지
        items = [self._summary(n) for n in rows[start:start + size]]
        return NoticeListResponse(items=items, page=page, size=size, total=len(rows), excluded_other_region=excluded)

    def peers(self, region: str | None, industry: str | None) -> dict:
        """같은 업종·지역 기업이 볼 만한 모집 중 공고: 분야별 개수와 마감 임박(api/services/industry_board.py)."""
        from tools.graphrag.region_filter import short_name, sido_of

        from .industry_board import INDUSTRIES, SOON_DAYS, board

        rows = [n for n in self._engine.notices if getattr(self._engine, "is_listed", self._engine.is_open)(n)]
        rows, _ = self._in_region(rows, region)
        label = "·".join(short_name(x, self._rg) for x in sorted(sido_of(region, self._rg))) if region and region != "REGION:NATIONWIDE" else None
        out = board(rows, industry, self._d_day)
        return {**out, "region_label": label, "soon_days": SOON_DAYS, "soon": [self._summary(n) for n in out["soon"]],
                "industries": [{"key": k, "label": name} for k, (name, _) in INDUSTRIES.items()]}

    def _sections_of(self, notice_id: str) -> list[dict]:
        if self._chunks is None:  # 청크 3만여 개를 공고별로 한 번만 묶어 둔다
            self._chunks = defaultdict(list)
            for c in getattr(self._engine, "chunks", []):
                self._chunks[c["notice_id"]].append(c)
        return self._chunks.get(notice_id, [])

    def _document_sections(self, notice_id: str) -> list[dict]:
        """신청할 때 내는 서류 구역(최대 4개). 화면의 제출 서류 확인과 공고 원문이 쓴다(2027-01-02)."""
        if self._documents is None:
            return []
        from agent.agents.notice_brief import apply_documents

        return apply_documents(self._documents().get(notice_id, []))[:4]

    def get(self, notice_id: str) -> NoticeDetail | None:
        """N-02 공고 상세. 없는 ID면 None(라우터가 404로 바꾼다)."""
        n = self._engine.by_id.get(notice_id)
        if n is None:
            return None
        if self._raw is None:
            self._raw = self._raw_loader()
        r = self._raw.get(notice_id, {})
        sections = [NoticeSection(chunk_id=c["chunk_id"], section=c["section"], origin=c["origin"], text=c["text"],
                                source_span=c.get("source_span")) for c in [*self._sections_of(notice_id), *self._document_sections(notice_id)]]
        return NoticeDetail(
            **self._summary(n).model_dump(),   # 카드 필드는 N-01과 똑같이
            application_start=r.get("application_start"),
            period_status=r.get("period_status"),
            apply_url=r.get("apply_url"),
            contact_text=r.get("contact_text"),
            attachments=r.get("attachments"),
            requirements_status=n.get("text_requirements") or "unparsed",
            related_count=max(len(self._group(n.get("related_group_id"))) - 1, 0),
            sections=sections,
        )

    def _group(self, gid: str | None) -> list[dict]:
        if not gid:
            return []
        if self._groups is None:
            self._groups = defaultdict(list)
            for n in self._engine.notices:
                if n.get("related_group_id"):
                    self._groups[n["related_group_id"]].append(n)
        return self._groups.get(gid, [])

    def related(self, notice_id: str) -> dict | None:
        """N-04 같은 묶음(related_group_id: 차수·추가 모집 등 정리층이 묶은 공고)의 다른 공고. 없는 ID면 None.
        모집 중 먼저, 그 안에서 마감 가까운 순. 마감 보관 공고도 넣는다(is_open=false)."""
        n = self._engine.by_id.get(notice_id)
        if n is None:
            return None
        gid = n.get("related_group_id")
        sib = [m for m in self._group(gid) if m["notice_id"] != notice_id]
        sib.sort(key=lambda m: (not self._engine.is_open(m), m.get("deadline") is None, m.get("deadline") or "", m["notice_id"]))
        links = self._notice_links(n)
        linked = {x["notice_id"] for x in (links["previous"], links["following"], links["same_as"], links["parent"]) if x} | {x.notice_id for x in links["children"]}
        sib = [m for m in sib if m["notice_id"] not in linked]  # 확실히 이어진 공고는 '비슷한 이름'에 되풀이하지 않는다
        return {"notice_id": notice_id, "related_group_id": gid, "items": [self._summary(m) for m in sib], "total": len(sib), "links": links}

    def _notice_links(self, n: dict) -> dict:
        """이 공고의 통합공고 사업·통합 공고·앞뒤 공고(근거와 한계는 notice_links.py 머리말)."""
        from .notice_links import UMBRELLA, NoticeLinks, mark_of

        if self._raw is None:
            self._raw = self._raw_loader()
        dup = getattr(self._engine, "duplicate_of", {})
        if self._links is None:
            from tools.graphrag.orgs import org_key

            self._links = NoticeLinks(self._engine.notices, self._raw, org_key, dup)
        ln, nid, by_id = self._links, n["notice_id"], self._engine.by_id

        def one(link: tuple[str, str] | None) -> dict | None:
            m = by_id.get(link[0]) if link else None
            return {**self._summary(m).model_dump(), "kind": link[1]} if m else None

        def many(ids) -> list[NoticeSummary]:  # 모집 중인 것만, 마감 가까운 순
            ms = [m for i in ids if i != nid and (m := by_id.get(i)) and self._engine.is_open(m)]
            return [self._summary(m) for m in sorted(ms, key=lambda m: (m.get("deadline") is None, m.get("deadline") or "", m["notice_id"]))]

        program = ln.program_of(nid)
        members = many(ln.programs.get(program, [])) if program else []
        edited = (self._raw.get(nid) or {}).get("source_updated_at") or ""
        return {"mark": mark_of(n.get("title")), "previous": one(ln.previous.get(nid)), "following": one(ln.following.get(nid)),
                "same_as": one((dup[nid], "DUPLICATE")) if nid in dup else None,
                "is_umbrella": bool(UMBRELLA.search(n.get("title") or "")) and nid not in ln.parent,
                "parent": one((ln.parent[nid], "UMBRELLA")) if nid in ln.parent else None, "children": many(ln.children.get(nid, [])),
                "program_name": program, "program_total": max(len(ln.programs.get(program, [])) - 1, 0) if program else 0,
                "program_open": len(members), "program_items": members[:PROGRAM_LIMIT],
                # 올린 날 안에 고친 것은 흔해 알리지 않는다
                "edited_on": edited[:10] if edited and n.get("published_at") and edited[:10] > n["published_at"][:10] else None}
