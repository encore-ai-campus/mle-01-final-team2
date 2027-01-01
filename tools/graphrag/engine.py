"""그래프 RAG 최소 구현: 구조 조건 평가 + 지역 계층 확장 + 청크 검색 + 근거 출력.

흐름: 프로필 -> (1) 모집 중 공고의 구조화 조건 평가(규칙) -> (2) 불가 공고 제외 -> (3) 질문으로 BM25 검색 -> (4) 판정·조건 표·근거 청크 출력.
LLM은 쓰지 않는다. 설명 생성은 이 출력(근거 문장·경로)을 입력으로 받는 별도 단계다.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from copy import copy
from datetime import date

from . import ask_limits, cleaned, gold_bridge
from .clock import is_integrated, past_year, past_year_plan, today_kst
from . import provisional
from .data import load_all
from .evaluator import (
    DEFAULT_OPTIONS,
    basic_conditions_met,
    missing_inputs,
    ELIGIBLE,
    NOT_ELIGIBLE,
    Profile,
    RuleOptions,
    evaluate_notice,
)
from .region_filter import (
    RegionFacts,
    region_facts,
    short_name,
    sidos_in_text,
    sido_of,
)

PLACE_WORDS = {"지역", "지방", "소재", "관내", "전체"}  # 지역명 옆에 붙는 말. 이 말만 남으면 주제가 없는 질문이다
LOCAL_MIN_RATIO = 0.5  # 같은 지역 공고를 앞으로 올리는 관련도 하한(가장 높은 검색 점수 대비). 2026-12-02 사용자 결정(팀 검토 전)
CHAT_MIN_RATIO = 0.75  # 챗봇의 관련도 하한. BM25+벡터 점수는 1/(60+순위)의 합이라 폭이 좁아, 0.5로는 60등 공고도 관련 있다고 본다(2026-12-28)
TITLE_WEIGHT = 0.5  # 챗봇: 질문의 주제 낱말이 제목에 모두 있을 때 더하는 점수(1위 검색 점수 대비). 첨부 한 구절만 맞은 공고가 앞서던 것을 막는다(2026-12-28)
PAST_YEAR_WEIGHT = 0.9  # 해가 지난 마감일 없는 공고의 순위 점수에 곱한다(clock.past_year). 관련이 비슷하면 올해 공고가 앞선다(2027-01-02)
from .search import BM25


def title_match(core: str, titles: dict[str, str]) -> dict[str, float]:
    """질문의 주제 낱말이 제목에 얼마나 있나(0~1). '지원'처럼 여러 제목에 흔한 말은 적게, 드문 말은 크게 센다. 어느 제목에도 없는 말은 세지 않는다."""
    flat = {nid: re.sub(r"\s", "", t or "").lower() for nid, t in titles.items()}
    weight = {}
    for w in {w.lower() for w in core.split() if len(w) >= 2}:
        if df := sum(w in t for t in flat.values()):
            weight[w] = math.log(len(flat) / df)
    total = sum(weight.values())
    return {nid: got / total for nid, t in flat.items() if (got := sum(v for w, v in weight.items() if w in t))} if total else {}


def _snapshot_today(default: str = "2026-11-24") -> str:
    """판정 기준일 = 정리층 스냅숏 날짜(data/cleaned/LATEST의 YYYYMMDD). 같은 데이터면 같은 판정(재현성). 없으면 2026-11-24."""
    try:
        s = (cleaned.CLEANED / "LATEST").read_text(encoding="utf-8").strip()
    except OSError:
        return default
    ok = len(s) == 8 and s.isdigit() or len(s) == 13 and s[:8].isdigit() and s[8] == "_" and s[9:].isdigit()  # YYYYMMDD[_HHMM]
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if ok else default


TODAY = _snapshot_today()  # 기존 평가 도구의 재현 기준일. 서비스의 오늘 날짜와 구분한다.



INDIVIDUAL_MODES = ("strict", "loose")
INDIVIDUAL_TYPES = {"일반인", "대학생", "청소년"}  # 개인이 신청하는 K-Startup 신청 대상(web/lib/profile.ts INDIVIDUAL_TYPES와 같다)


def individual_ok(e: dict, mode: str, notice: dict | None = None) -> bool:
    """개인 신청자 거르기. 예비창업자 조건도 attribute가 applicant_type으로 나온다(evaluator._evaluate_in_group).
    사용자가 신청 대상을 비워 판정이 UNKNOWN이어도, 공고의 신청 대상 목록(K-Startup aply_trgt)에 개인 유형이 있는지로 거른다.
    판정(verdict)은 바꾸지 않고 거르기에만 쓴다."""
    options = {c["cond_id"]: set((c.get("value") or {}).get("options") or [])
               for c in (notice or {}).get("conditions", []) if c.get("attribute") == "applicant_type"}
    sts = set()
    for c in e.get("filter_conditions", e["conditions"]):
        if c.attribute != "applicant_type":
            continue
        st = c.status
        if st == "UNKNOWN" and options.get(c.cond_id):
            st = "SATISFIED" if options[c.cond_id] & INDIVIDUAL_TYPES else "UNSATISFIED"
        sts.add(st)
    if not sts and notice:  # 신청 대상 필드가 없는 공고(기업마당): 글에서 추정한 값(individual.py)으로 거른다
        hint = notice.get("individual_hint")
        sts = {"SATISFIED"} if hint == "YES" else {"UNSATISFIED"} if hint == "NO" else set()
    if mode == "strict":
        return "SATISFIED" in sts
    return "UNSATISFIED" not in sts or "SATISFIED" in sts


class Engine:
    def __init__(self, use_cleaned: bool | None = None, *, live: bool = False, as_of: date | None = None,
                 include_development_gold: bool | None = None, service_review_root=None):
        # 기본은 기존 평가·내보내기의 재현성을 유지한다. API는 live=True로 한국 날짜를 매번 읽는다.
        if live and as_of is not None:
            raise ValueError("live와 고정 기준일 as_of는 함께 쓸 수 없다")
        self._live = live
        self._as_of = as_of if as_of is not None else date.fromisoformat(TODAY)
        self._include_development_gold = (not live if include_development_gold is None
                                          else include_development_gold)
        self._service_review_root = service_review_root
        # 정리 층(data/cleaned)이 있으면 그것을 쓰고, 없으면 원본 파서 결과를 직접 읽는다
        use = cleaned.available() if use_cleaned is None else use_cleaned
        d = cleaned.load_cleaned() if use else load_all()
        self.input_layer = "cleaned" if use else "parsed"

        self.rg, self.notices, self.chunks, self.skipped = d["rg"], d["notices"], d["chunks"], d["skipped"]
        self._all_chunks = self.chunks  # 검색용으로 거른 사본(with_search_eligibility)에서도 검수 원문은 전체 청크로 견준다
        # 사람이 검수한 본문 요건(2-4 정답셋)을 붙인다. 검수 반영 0건이면 아무것도 바뀌지 않는다
        # 서비스 검수 큐(B-3 ②)에서 VERIFIED로 반영된 공고도 붙인다. 공고 전체 확인이면 text_requirements=reviewed가 된다
        if self._include_development_gold:
            reviewed = (gold_bridge.load_all(service_root=service_review_root)
                        if service_review_root is not None else gold_bridge.load_all())
        else:
            reviewed = (gold_bridge.load_service(service_root=service_review_root)
                        if service_review_root is not None else gold_bridge.load_service())
        self.gold_notices = gold_bridge.attach(self.notices, reviewed, self.chunks)
        self.by_id = {n["notice_id"]: n for n in self.notices}
        self.bm25 = BM25(self.chunks)
        self.refresh_duplicates()

    def with_search_eligibility(self, metadata: list[dict], *, reuse: Engine | None = None) -> Engine:
        """Return an isolated, fail-closed search view for explicit validation.

        Not wired into service startup: current-snapshot eligibility data must be
        supplied and validated before production rollout. Structured eligibility
        conditions and notice scope are shared unchanged with the source engine.
        """
        result = copy(self)
        result.chunks, result.search_eligibility_counts = cleaned.select_search_chunks(self.chunks, metadata)
        if (reuse is not None and result.chunks == reuse.chunks and reuse.bm25.docs is reuse.chunks
                and reuse.bm25.k1 == 1.5 and reuse.bm25.b == 0.75):
            result.chunks = reuse.chunks
            result.bm25 = reuse.bm25
        else:
            result.bm25 = BM25(result.chunks)
        return result

    @property
    def reference_date(self) -> date:
        """목록·D-day·직접 판정이 공유하는 기준일. live에서는 서버 재시작 없이 날짜가 바뀐다."""
        return today_kst() if self._live else self._as_of

    def refresh_duplicates(self) -> None:
        """같은 포털에 두 번 등록된 같은 공고(duplicates.py). 모집 중 목록·추천에서 다른 ID는 빼고, ID로는 둘 다 열린다."""
        from .duplicates import duplicate_of
        from .orgs import org_key

        self.duplicate_of = duplicate_of(self.notices, self.is_open, org_key)

    def is_listed(self, n: dict) -> bool:
        """모집 중 목록·추천에 보일 공고: 모집 중이고 다른 공고의 중복 등록이 아니다."""
        return self.is_open(n) and n["notice_id"] not in self.duplicate_of

    def reload_reviews(self, service_root=None) -> dict:
        """검수 결과(정답셋 + 서비스 검수 큐 ingest)를 다시 읽어 붙인다. API를 다시 띄우지 않고 판정에 반영한다.
        새 결과를 먼저 다 읽은 뒤 떼고 붙이므로 파일을 읽다 실패하면 지금 상태를 그대로 둔다."""
        configured_root = getattr(self, "_service_review_root", None)
        root = (configured_root if service_root is None and configured_root is not None
                else gold_bridge.SERVICE_ROOT if service_root is None else service_root)
        include_development_gold = getattr(self, "_include_development_gold", True)
        gold = (gold_bridge.load_all(service_root=root) if include_development_gold
                else gold_bridge.load_service(service_root=root))
        before = sum(1 for n in self.notices if "gold_requirements" in n)
        gold_bridge.detach(self.notices)
        self.gold_notices = gold_bridge.attach(self.notices, gold, getattr(self, "_all_chunks", None))
        self.refresh_duplicates()  # 검수 요건이 붙은 쪽을 남기므로 다시 정한다
        return {"before": before, "after": self.gold_notices,
                "reviewed": sum(1 for n in self.notices if n.get("gold_requirements") and n["text_requirements"] == "reviewed")}

    def region_facts(self, n: dict) -> RegionFacts:
        """공고 지역 정보(제목·지역 태그에서 나온다). 공고 자료는 엔진이 사는 동안 바뀌지 않아 한 번만 계산한다."""
        cache = self.__dict__.setdefault("_region_facts", {})
        facts = cache.get(n["notice_id"])
        if facts is None:
            facts = cache[n["notice_id"]] = region_facts(n, self.rg)
        return facts

    def is_open(self, n: dict) -> bool:
        if not n["is_open"]:
            return False
        if past_year_plan(n.get("title"), n["apply_status_kind"], n.get("deadline"), self.reference_date):
            return False
        return not (n.get("deadline") and n["apply_status_kind"] == "DATE_RANGE" and n["deadline"] < self.reference_date.isoformat())

    def past_year_ids(self, ids, question: str = "") -> set[str]:
        """해가 지난 마감일 없는 공고. 질문이 지난해를 콕 집어 말하면 비운다."""
        today = self.reference_date
        if any(int(y) < today.year for y in re.findall(r"(?<!\d)20\d\d(?!\d)", question or "")):
            return set()
        return {i for i in ids if past_year((n := self.by_id[i]).get("title"), n.get("deadline"), today)}

    def evaluate_all(self, prof: Profile, include_closed: bool = False, opts: RuleOptions = DEFAULT_OPTIONS) -> list[dict]:
        out = []
        today = self.reference_date
        for n in self.notices:
            if not include_closed and not self.is_listed(n):
                continue
            # 임시 통과(PROVISIONAL_PASS_UNREVIEWED, 2026-12-09 사용자 결정·팀 검토 전). 꺼져 있으면 그대로
            out.append(provisional.apply(evaluate_notice(n, prof, self.rg, opts, today=today)))
        return out

    def query(self, prof: Profile, question: str = "", top: int = 10, include_closed: bool = False, source: str | None = None,
              search=None, match_check=None, include_other_regions: bool = False, individual: str | None = None,
              full_list: bool = False, memo: dict | None = None, fit_first: bool = False, search_for: str | None = None) -> dict:
        """search: (질문, 허용 공고 id 집합, top) -> [(점수, 청크)]. 비우면 BM25. 하이브리드(BM25+벡터 RRF)는 agent.rag가 준다.

        match_check: (질문, 허용 공고 id 집합) -> {..., "no_match": bool}. 주면 질문 주제에 맞는 공고가 없을 때 결과를 비우고
        `no_match`에 신호를 남긴다(`no_match.py`). 비우면 늘 검색 결과를 낸다.

        지역 검색 필터(결정 C-6 ②, region_filter.py): 프로필 지역이 있으면 다른 특정 시도 공고를 판정 뒤에 뺀다(판정은 그대로).
        include_other_regions=True면 빼지 않고 결과 맨 뒤로 보내며 `other_region=True`로 표시한다. 전국·지역 모름 공고는 늘 남긴다.
        전 시도 태그지만 다른 시도 사업일 수 있는 공고는 빼지 않고 같은 지역 공고 뒤로 보내며 `maybe_other_region`에 그 시도 이름을 둔다.
        counts·candidates는 필터 뒤 수이고, 뺀 수는 `region_filter`에 남긴다.

        individual: 개인(예비창업자) 신청자 거르기(2026-12-03 사용자 결정, 팀 검토 전). 판정은 그대로 두고 top으로 자르기 전에 거른다.
        "strict"는 신청 대상·예비창업자 조건이 충족(SATISFIED)인 공고만, "loose"는 미충족(UNSATISFIED)인 공고만 뺀다(확인 필요도 남김).
        None이면 거르지 않는다. 뺀 수는 `individual_filter`에 남긴다.

        full_list: 공고 찾기 화면용(2026-12-17 사용자 결정, 팀 검토 전). 조건 미충족 공고도 결과 맨 뒤에 넣는다(판정 사유와 함께).
        다른 시도 공고는 위 지역 검색 필터를 그대로 따른다(C-6).

        fit_first: 챗봇용(2026-12-28). "내 조건을 충족하는 공고"처럼 맞는 공고를 달라는 질문이면 조건 충족 → 기본 조건 충족 → 확인 필요 순으로 고른다.
        챗봇은 관련이 적은 공고(CHAT_MIN_RATIO)와, 질문에 없는 업종만 받는 공고(industries.limited_to)를 뒤로 보낸다. 빼지는 않는다.
        주제 낱말이 없으면 검색하지 않고 판정한 공고 전체에서 고른다. 검색이 글이 비슷한 공고만 남겨 충족 공고를 빠뜨리던 것을 막는다.

        챗봇 질문의 마감 시기·금액 조건(ask_limits)은 공고 값으로 거르고, 나머지 말로만 찾는다.

        search_for: 질문 대신 찾을 말(챗봇이 일상어를 공고 말로 바꾼 것, agent/reread.py). 빈 문자열이면 주제 없이 판정 순으로 고른다.
        마감·금액 조건은 이때도 원래 질문에서 읽는다.

        memo: 요청 하나 안에서 같은 조건의 판정을 다시 쓰는 그릇(relax_hints). 판정은 질문·출처·지역 필터와 상관없다.
        요청이 끝나면 부르는 쪽이 버린다(이용자 조건을 엔진에 남기지 않는다)."""
        key = (repr(prof), include_closed)
        if memo is not None and key in memo:
            ev = memo[key]
        else:
            ev = self.evaluate_all(prof, include_closed)
            if memo is not None:
                memo[key] = ev
        if source:
            ev = [e for e in ev if self.by_id[e["notice_id"]]["source"] == source]
        user_sidos = sido_of(prof.region, self.rg) if prof.region else set()
        region = {e["notice_id"]: self.region_facts(self.by_id[e["notice_id"]]) for e in ev} if user_sidos else {}
        other = {nid for nid, r in region.items() if r.is_other(user_sidos)}
        # 전 시도 태그지만 다른 시도 사업일 수 있는 공고: 빼지 않고 뒤로 보내며 표시(maybe_regional_sidos, 2026-12-02 사용자 결정·팀 검토 전)
        maybe = {nid: "·".join(short_name(x, self.rg) for x in sorted(r.maybe)) for nid, r in region.items() if r.is_maybe_other(user_sidos)}
        region_filter = {"applied": bool(user_sidos), "user_sido": sorted(user_sidos), "maybe_other_region": len(maybe),
                         "user_sido_label": "·".join(short_name(s, self.rg) for s in sorted(user_sidos)) or None,
                         "include_other_regions": include_other_regions, "other_region": len(other),
                         "other_region_counts": dict(Counter(e["verdict"] for e in ev if e["notice_id"] in other)),
                         "excluded_other_region": 0 if include_other_regions else len(other)}
        if not include_other_regions:
            ev = [e for e in ev if e["notice_id"] not in other]
        individual_filter = None
        if individual in INDIVIDUAL_MODES:
            kept = [e for e in ev if individual_ok(e, individual, self.by_id[e["notice_id"]])]
            individual_filter = {"mode": individual, "excluded": len(ev) - len(kept)}
            ev = kept
        limits = ask_limits.parse(question, self.reference_date) if fit_first else None
        if limits:
            ev = [e for e in ev if limits.ok(self.by_id[e["notice_id"]])]
        asked = question  # 이용자가 쓴 그대로(내 조건 요청인지, 업종을 말했는지 볼 때)
        if limits is not None and (limits or limits.by_amount):
            question = limits.text
        if search_for is not None:
            question = search_for
        if memo is not None:
            memo["shown"] = ev  # 거르고 남아 counts로 센 공고의 판정(질문 고르기, api/services/next_question.py)
        # 사용자 시도 전용 공고(예: [서울] …, K-Startup 지역 서울): 관련도가 충분하면 전국 공고보다 먼저 보인다(2026-12-02 사용자 결정·팀 검토 전)
        local = {e["notice_id"] for e in ev if user_sidos and region[e["notice_id"]].is_local(user_sidos)}
        counts = Counter(e["verdict"] for e in ev)
        basic_met = sum(1 for e in ev if basic_conditions_met(e))  # 확인 필요 중 '기본 조건 충족 · 개별 조건 확인'(표시용)
        # '기본 조건 확인 필요' 공고에서 비어 있는 내 조건(많은 순). 넣으면 판정할 수 있는 공고 수
        missing = Counter(f for e in ev if not basic_conditions_met(e) for f in missing_inputs(e))
        cand = {e["notice_id"]: e for e in ev if full_list or e["verdict"] != NOT_ELIGIBLE}
        n_cand = sum(1 for e in cand.values() if e["verdict"] != NOT_ELIGIBLE)  # 후보 수는 full_list여도 조건 미충족을 세지 않는다
        # 맨 뒤로 보낼 공고: 다른 지역(포함할 때), full_list면 조건 미충족 전부
        tail = other | ({nid for nid, e in cand.items() if e["verdict"] == NOT_ELIGIBLE} if full_list else set())
        ranked: list[dict] = []
        from .no_match import APPLICANT_AGE, asks_fit, core_query, topic_words

        signals = match_check(question, set(cand)) if (match_check and question.strip() and cand) else None
        if signals and signals.get("no_match") and search_for:
            # 바꾼 말은 '필요한 것 + 업종'처럼 여러 낱말이라 한 공고에 다 나오지 않기 쉽다. 이웃한 두 낱말이나
            # 긴 낱말('판로개척') 하나라도 맞으면 찾는다
            # ('소상공인·중소기업' 같은 신청자 낱말은 어느 공고에나 있어 맞는 것으로 치지 않는다)
            words = [w for w in search_for.split() if topic_words(w)]
            for part in [*(f"{a} {b}" for a, b in zip(words, words[1:]) if len(words) > 2), *(w for w in words if len(w) >= 4)]:
                if not (s2 := match_check(part, set(cand))).get("no_match"):
                    signals = s2
                    break
        if signals and signals.get("no_match"):
            return {"counts": dict(counts), "basic_met": basic_met, "missing_inputs": missing.most_common(), "evaluated": len(ev), "candidates": n_cand, "results": [], "no_match": signals,
                    "region_filter": region_filter, "individual_filter": individual_filter}
        from . import industries

        def tier(e: dict) -> int:
            return 0 if e["verdict"] == ELIGIBLE else 1 if basic_conditions_met(e) else 2

        from tools.notice_scope import shut_out  # 늦게 불러 순환 참조를 피한다

        said = industries.named(" ".join([asked, question, *(prof.industry_sectors or [])]))

        def other_industry(nid: str) -> bool:
            """질문에 없는 업종만 받는 공고인가. 조건 충족이면 업종도 맞는 것이라 보지 않는다."""
            e = cand[nid]
            if e["verdict"] == ELIGIBLE:
                return False
            if scope := (getattr(self, "scopes", None) or {}).get(nid):  # 미리 읽어 둔 신청 범위(tools/notice_scope.py)
                return shut_out(scope, question, said)
            texts = [c.evidence for c in e["conditions"] if c.status == "UNKNOWN" and c.attribute not in ("region", "applicant_type")]
            only = industries.limited_to(self.by_id[nid].get("title"), texts)
            return bool(only) and not only & said

        def by_id_won(nid: str) -> int:
            return self.by_id[nid].get("support_amount_max") or 0

        fit = fit_first and (asks_fit(asked) or search_for == "")
        # 마감·금액 조건만 말한 질문은 찾을 주제가 없다. 조건에 맞는 공고를 판정 순으로 보인다
        listing = fit_first and (search_for == "" or bool(limits is not None and (limits or limits.by_amount) and not topic_words(question)))
        core = core_query(APPLICANT_AGE.sub(" ", question) if fit else question)
        if question.strip() and not listing and not (fit and set(core.split()) <= PLACE_WORDS):
            # 검색은 질문의 내용 낱말로(지역명·부탁 낱말 제외, no_match.core_query). "서울에서 … 지원사업 알려줘"의 '서울'·'지원사업'이
            # "서울 소재"를 되풀이하는 무관한 공고를 끌어올리던 것을 막는다. 지역은 위 거르기가 맡는다. 2026-12-02 사용자 결정(팀 검토 전)
            hits = (search or self.bm25.search)(core or question, set(cand), top=top * 20)
            best: dict[str, tuple[float, list]] = {}
            for s, c in hits:
                b = best.setdefault(c["notice_id"], (s, []))
                if len(b[1]) < 3:
                    b[1].append(c)
            # "서울 지역 지원사업 알려줘"처럼 지역 말고 주제가 없는 질문은 그 지역 공고를 물은 것이다. 검색 점수로는 낱말만 겹치는
            # 전국 공고가 앞서므로 그 지역 전용 공고를 먼저 채우고 남는 자리에 전국 공고를 둔다(2026-12-27)
            named = local if set(core.split()) <= PLACE_WORDS and user_sidos & sidos_in_text(question, self.rg) else set()
            for nid in named & set(cand):
                best.setdefault(nid, (0.0, []))
            titled = {nid for nid in named if user_sidos & sidos_in_text(self.by_id[nid].get("title"), self.rg)}  # 태그만 그 지역인 공고보다 먼저
            # 구조 조건을 통과(PASS)한 공고를 먼저, 그다음 UNKNOWN. 같은 그룹 안에서는 검색 점수 순. 다른 지역 공고(포함할 때만)는 맨 뒤.
            # 같은 지역 전용 공고는 검색 점수가 1위의 LOCAL_MIN_RATIO 이상이면 맨 앞 묶음으로 올린다(관련 적은 지역 공고는 그대로)
            top_score = max((v[0] for v in best.values()), default=0.0)
            rank = {nid: v[0] for nid, v in best.items()}  # 순서를 정하는 점수
            ratio = CHAT_MIN_RATIO if fit_first else LOCAL_MIN_RATIO
            # 검색만으로 관련 있는 조건 충족 공고는 제목 점수가 기준을 올려도 밀리지 않는다
            close = {nid for nid, v in rank.items() if cand[nid]["verdict"] == ELIGIBLE and v >= ratio * top_score}
            if fit_first and top_score:
                for nid, m in title_match(core, {nid: self.by_id[nid].get("title") for nid in cand}).items():
                    if nid in best or m >= 0.5:  # 검색이 놓쳤어도 제목에 주제가 적힌 공고는 후보에 넣는다
                        best.setdefault(nid, (0.0, []))
                        rank[nid] = rank.get(nid, 0.0) + TITLE_WEIGHT * top_score * m
                top_score = max(rank.values())
            close |= {nid for nid, v in rank.items() if v >= ratio * top_score}
            wide = close | named | {nid for nid, v in rank.items() if v >= LOCAL_MIN_RATIO * top_score}  # 전용 공고와 두루 받는 공고를 견줄 범위
            # 앞으로 올리는 지역 공고는 결과의 절반까지(전국 핵심 공고가 밀려나지 않게)
            near = set([nid for nid in sorted(rank, key=lambda n: -rank[n])
                        if nid in local and top_score and nid in close][:max(1, (top + 1) // 2)]) | named
            order = {"PASS": 0, "UNKNOWN": 1}
            # 맞는 공고를 달라는 질문은 판정이 지역 우선보다 먼저다. 주제와 관련이 적은 공고가 판정만으로 올라오지 않게 점수가 높은 공고끼리만 견준다
            def chat_key(nid: str) -> tuple:
                if not fit_first:
                    return ()
                weak = nid not in close and nid not in named
                if limits.by_amount:  # '창업 지원금 큰 순': 관련 있는 공고 안에서 금액순
                    return (weak, -(by_id_won(nid)))
                return (nid not in wide, other_industry(nid), weak, tier(cand[nid]) if fit and not weak else 0)

            # 같은 묶음 안에서만 지난해 공고를 뒤로 보낸다. 묶음을 가르는 점수(close·wide)에 쓰면 관련 없는 올해 공고가 올라온다.
            # 여러 사업을 묶은 통합 공고도 같이 낮춘다: 아니면 올해 통합 공고가 질문에 바로 맞는 지난해 공고를 앞지른다
            past = self.past_year_ids(cand, asked)
            late = past | {nid for nid in rank if is_integrated(self.by_id[nid].get("title"))} if past else past
            ordered = sorted(best.items(), key=lambda x: (x[0] in tail, x[0] in maybe, *chat_key(x[0]), x[0] not in near, x[0] not in titled,
                                                          0 if fit else order.get(cand[x[0]]["structured"], 2),
                                                          -rank[x[0]] * (PAST_YEAR_WEIGHT if x[0] in late else 1)))[:top]
            for nid, (s, cs) in ordered:
                ranked.append({"score": round(s, 2), "chunks": cs, **cand[nid], "other_region": nid in other,
                               "maybe_other_region": maybe.get(nid)})
        else:
            def value(e: dict) -> tuple:
                return (-by_id_won(e["notice_id"]),) if limits is not None and limits.by_amount else ()

            past = self.past_year_ids(cand, asked)
            for e in sorted(cand.values(), key=lambda e: (e["notice_id"] in tail, e["notice_id"] in maybe, value(e),
                                                          (tier(e), other_industry(e["notice_id"])) if fit or listing else (),
                                                          e["notice_id"] in past, e["notice_id"] not in local))[:top]:  # 안정 정렬
                ranked.append({"score": None, "chunks": [], **e, "other_region": e["notice_id"] in other,
                               "maybe_other_region": maybe.get(e["notice_id"])})
        return {"counts": dict(counts), "basic_met": basic_met, "missing_inputs": missing.most_common(), "evaluated": len(ev), "candidates": n_cand, "results": ranked, "no_match": signals,
                "region_filter": region_filter, "individual_filter": individual_filter}

    def show(self, res: dict) -> str:
        lines = [f"평가 {res['evaluated']}건 → " + ", ".join(f"{k} {v}" for k, v in res["counts"].items()) + f" | 후보 {res['candidates']}건"]
        for i, r in enumerate(res["results"], 1):
            n = self.by_id[r["notice_id"]]
            lines.append(f"\n{i}. [{n['source']}] {n['title'][:60]}  ({r['verdict']}, 구조조건 {r['structured']}, 사유 {','.join(r['reasons']) or '-'})")
            lines.append(f"   {n['detail_url']}  | 수집 {n['fetched_at'][:10]}  | 마감 {n.get('deadline') or n['apply_status_kind']}")
            for c in r["conditions"]:
                p = " → ".join(c.path) if c.path else ""
                fl = f" ⚠{','.join(c.flags)}" if c.flags else ""
                lines.append(f"   - {c.attribute}({c.strength}) {c.status}: {c.reason} {p}{fl}  [{c.evidence}]")
            for c in r["chunks"][:1]:
                lines.append(f"   근거 청크[{c['section']}/{c['origin']}]: {c['text'][:140].replace(chr(10), ' ')}…")
        return "\n".join(lines)
