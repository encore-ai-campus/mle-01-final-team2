"""규칙 판정 서비스. 지금은 tools/graphrag 엔진을 감싼다.

규칙 평가기를 rules/ 패키지로 옮기면(기초 설계서 §13) 이 파일의 import만 바꾼다. 판정 로직을 여기에 다시 쓰지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import asdict
from datetime import date
from functools import lru_cache, partial
from typing import Protocol

from ..schemas.eligibility import ApplicantProfile, EligibilityRequest, EligibilityResponse

META = ("title", "source", "detail_url", "fetched_at", "deadline")
SORT_META = ("support_amount_max", "published_at", "application_start")  # 공고찾기 결과 정렬용(2026-12-14)
# REQ_UNPARSED 공고에 붙일 자격 요건 원문 구역(앞 순서 우선). 판정은 바꾸지 않는다(결정 B-3: 검수 전에는 원문 표시)
UNPARSED_SECTIONS = (("eligibility_api", "신청 자격(공고 요약)"), ("att_eligibility", "첨부 공고문 · 신청 자격"),
                     ("att_exclusion", "첨부 공고문 · 신청 제외 대상"))
MAX_UNPARSED = 3
RELAX_LABEL = {"region": "지역", "business_age_years": "업력", "business_start_date": "사업 개시일", "founder_age": "대표자 나이",
               "birth_date": "생년월일", "pre_founder": "예비창업자", "applicant_type": "신청 대상", "sme_status": "중소기업 여부", "sme_cert_valid_until": "확인서 유효기간",
               "sme_facts": "중소기업 상세", "business_types": "사업 형태", "certifications": "보유 인증", "employees": "상시 근로자 수", "industry_sectors": "업종",
               "revenue_krw": "매출액"}
UNPARSED_CHARS = 600


def _profile_for_engine(profile: ApplicantProfile):
    """Pass validated facts through; evaluator reads them only for explicit v2 bindings."""
    from tools.graphrag.evaluator import Profile

    payload = profile.model_dump(exclude={"fact_contract"})
    if profile.fact_contract is not None:
        payload["fact_contract"] = profile.fact_contract.model_dump(mode="json")
    return Profile(**payload)


def unparsed_excerpts(chunks: list[dict]) -> list[dict]:
    """한 공고의 청크에서 자격·제외 구역을 골라 원문 발췌로 돌려준다. 같은 글은 한 번만."""
    out, seen = [], set()
    for kind, label in UNPARSED_SECTIONS:
        for c in chunks:
            if c["section"].split("@")[0] != kind:
                continue
            text = " ".join(c["text"].split())
            if len(text) < 15 or text[:80] in seen:
                continue
            seen.add(text[:80])
            cut = text if len(text) <= UNPARSED_CHARS else text[:UNPARSED_CHARS].rstrip() + "…"
            out.append({"chunk_id": c["chunk_id"], "section": c["section"], "label": label, "text": cut})
            if len(out) >= MAX_UNPARSED:
                return out
    return out


class EligibilityService(Protocol):
    def judge(self, req: EligibilityRequest) -> EligibilityResponse: ...

    def judge_notice(self, notice_id: str, profile: ApplicantProfile) -> EligibilityResponse: ...

    def next_question(self, req: EligibilityRequest) -> dict | None: ...


class NoticeNotFound(KeyError):
    pass


class EngineEligibilityService:
    """tools.graphrag.engine.Engine 위의 얇은 어댑터. 엔진은 처음 쓸 때 한 번만 데이터를 읽는다."""

    def __init__(self, use_cleaned: bool | None = None, retriever=None, *, live: bool = True,
                 as_of: date | None = None, include_development_gold: bool | None = None,
                 service_review_root=None):
        from tools.graphrag.engine import Engine  # 무거운 데이터 적재를 import 시점으로 당기지 않는다

        # Engine live mode loads only independently reviewed service conditions.
        engine_options = {"live": live}
        if as_of is not None:
            engine_options["as_of"] = as_of
        if include_development_gold is not None:
            engine_options["include_development_gold"] = include_development_gold
        if service_review_root is not None:
            engine_options["service_review_root"] = service_review_root
        self._engine = Engine(use_cleaned=use_cleaned, **engine_options)
        self.retriever = retriever  # agent.rag.HybridRetriever. None이면 엔진의 BM25만 쓴다(attach_retriever로 붙인다)
        self._chunks_by: dict[str, list[dict]] | None = None
        from .auto_table_verdict import attach

        attach(self._engine)  # 네 구분 자동 판정(ADR-0021). 꺼져 있거나 파일이 없으면 아무것도 바꾸지 않는다
        from tools import notice_scope

        notice_scope.attach(self._engine)  # 챗봇 추천 순서에 쓰는 신청 범위. 없으면 업종 이름 규칙으로 정한다

    def attach_retriever(self, retriever) -> None:
        self.retriever = retriever

    def _notice_chunks(self, notice_id: str) -> list[dict]:
        if self._chunks_by is None:
            by: dict[str, list[dict]] = {}
            for c in self._engine.chunks:
                by.setdefault(c["notice_id"], []).append(c)
            self._chunks_by = by
        return self._chunks_by.get(notice_id, [])

    def _row(self, r: dict, profile: dict | None = None, compact: bool = False) -> dict:
        """compact(공고 찾기 목록, 2026-12-17): 목록 카드에 쓰지 않는 것을 뺀다 — 원문 발췌·요건 논리·조건 근거 문장,
        조건 미충족 공고의 확인할 항목. 상세 화면은 judge_notice로 전부 받는다."""
        from tools.graphrag.region_filter import region_label

        from tools.graphrag.evaluator import basic_conditions_met, individual_conditions

        from .checklist import checklist

        n = self._engine.by_id.get(r["notice_id"], {})
        unparsed, items = [], []
        if "REQ_UNPARSED" in r.get("reasons", []) and not (compact and r.get("verdict") == "NOT_ELIGIBLE"):
            # 판정은 그대로. 원문 발췌와 직접 확인할 항목만 붙인다
            chunks = self._notice_chunks(r["notice_id"])
            unparsed = [] if compact else unparsed_excerpts(chunks)
            items = checklist(chunks, profile, self._engine.rg.name)
        label = region_label(n, self._engine.rg)[1] if n else None
        basic = basic_conditions_met(r)
        conds = [asdict(c) for c in r["conditions"]]
        if compact:
            # 카드는 사유 글을 미충족과 꼭 필요한(hard) 모름 조건에만 쓴다. 나머지는 개수만 센다
            conds = [{**c, "evidence": "", "path": None, "flags": [],
                      "reason": c["reason"] if c["status"] == "UNSATISFIED" or (c["status"] == "UNKNOWN" and c["strength"] == "hard") else ""}
                     for c in conds]
        return {**{k: v for k, v in r.items() if k not in ("conditions", "chunks", "filter_conditions", "individual", *(("requirements",) if compact else ()))},
                **{k: n.get(k) for k in META}, "organization": n.get("org"), **{k: n.get(k) for k in SORT_META}, "conditions": conds, "unparsed_text": unparsed,
                "checklist": items, "region_label": label, "basic_met": basic,
                "individual_conditions": (r.get("individual") or individual_conditions(r)) if r.get("verdict") == "NEEDS_CHECK" else []}

    def judge(self, req: EligibilityRequest, *, hints: bool = True, fit_first: bool = False,
              search_for: str | None = None) -> EligibilityResponse:
        """hints: 후보가 0건일 때 풀어 볼 조건(relax_hints)을 찾을지. 조건마다 판정·검색을 다시 해 몇 배 걸리므로
        그 결과를 쓰지 않는 챗봇(judge_for_agent)은 끈다."""
        from tools.graphrag import no_match

        search = self.retriever.search if self.retriever is not None else None
        check = None
        if no_match.enabled():
            check = self.retriever.match_signals if self.retriever is not None else no_match.bm25_signals(self._engine.bm25)
        memo: dict = {}
        res = self._engine.query(_profile_for_engine(req.profile), req.question, req.top, req.include_closed, req.source,
                                 search=search, match_check=check, include_other_regions=req.include_other_regions,
                                 individual=req.individual_filter, full_list=req.full_list, memo=memo, fit_first=fit_first, search_for=search_for)
        prof = req.profile.model_dump(mode="json")
        rf = res.get("region_filter") or {}
        out = EligibilityResponse(evaluated=res["evaluated"], candidates=res["candidates"], counts=res["counts"],
                                  basic_met_count=res.get("basic_met", 0),
                                  missing_inputs=[{"field": f, "notices": n} for f, n in res.get("missing_inputs", [])],
                                  results=[self._row(r, prof, compact=req.full_list) for r in res["results"]], input_layer=self._engine.input_layer,
                                  searched={"notices": res["evaluated"], "source": req.source or "ALL",
                                            "include_closed": req.include_closed, "with_question": bool(req.question.strip()),
                                            "include_other_regions": req.include_other_regions,
                                            "excluded_other_region": rf.get("excluded_other_region", 0)},
                                  region_filter=rf or None, excluded_other_region=rf.get("excluded_other_region", 0),
                                  individual_filter=res.get("individual_filter"))
        # 검토할 공고(조건 미충족 아님)가 없으면 조건을 풀어 볼 안내를 붙인다. full_list면 미충족만 있어도 결과가 비지 않는다
        if not any(r["verdict"] != "NOT_ELIGIBLE" for r in res["results"]):
            codes = ["NO_MATCH", "NO_TOPIC_MATCH"] if (res.get("no_match") or {}).get("no_match") else ["NO_MATCH"]
            out = out.model_copy(update={"reason_codes": codes, "relax_hints": self.relax_hints(req, search, check, memo) if hints else []})
        return out

    def relax_hints(self, req: EligibilityRequest, search=None, match_check=None, memo: dict | None = None) -> list[dict]:
        """후보가 0건일 때(EX-01, 명세 E-01): 조건을 하나씩 풀어 다시 판정하고, 후보가 생기는 것만 알려 준다.
        조건 값은 돌려주지 않고 필드 이름과 후보 수만 준다."""
        from tools.graphrag.evaluator import Profile

        base = req.profile.model_dump(exclude={"fact_contract"})
        other = req.include_other_regions
        tries: list[tuple[str, str, dict, str, bool, str | None]] = []
        if req.question.strip():
            tries.append(("question", "검색어 비우기", base, "", req.include_closed, req.source))
        if req.source:
            tries.append(("source", "출처 전체로", base, req.question, req.include_closed, None))
        if not req.include_closed:
            tries.append(("include_closed", "마감 공고 포함", base, req.question, True, req.source))
        for f, v in base.items():
            if v not in (None, "", [], {}):
                tries.append((f, f"{RELAX_LABEL.get(f, f)} 비우기", {**base, f: None}, req.question, req.include_closed, req.source))
        hints = []
        for field_name, label, prof, q, closed, src in tries:
            r = self._engine.query(Profile(**prof), q, 1, closed, src, search=search, match_check=match_check,  # 질문 주제 검사도 같이
                                   include_other_regions=other, individual=req.individual_filter, memo=memo)
            if r["results"]:
                hints.append({"field": field_name, "label": label, "candidates": r["candidates"]})
        if not other and base.get("region"):  # 지역 검색 필터(C-6 ②)를 풀면 후보가 생기는지. 판정 조건이 아니라 검색 범위다
            r = self._engine.query(Profile(**base), req.question, 1, req.include_closed, req.source, search=search,
                                   match_check=match_check, include_other_regions=True, individual=req.individual_filter, memo=memo)
            if r["results"]:
                hints.append({"field": "include_other_regions", "label": "다른 지역 공고 포함", "candidates": r["candidates"]})
        if req.individual_filter == "strict":  # 개인 신청이 확인된 공고가 없으면 '확인 필요도 보기'로 풀었을 때 후보 수
            r = self._engine.query(Profile(**base), req.question, 1, req.include_closed, req.source, search=search,
                                   match_check=match_check, include_other_regions=other, individual="loose", memo=memo)
            if r["results"]:
                hints.append({"field": "individual_filter", "label": "개인 신청 확인 필요 공고도 보기", "candidates": r["candidates"]})
        return hints

    def _evaluate(self, notice_id: str, prof) -> dict:
        """공고 하나의 판정(임시 통과·자동 판정까지). 목록 판정(engine.evaluate_all)과 같은 결과다."""
        from tools.graphrag import provisional
        from tools.graphrag.clock import today_kst
        from tools.graphrag.evaluator import evaluate_notice

        e = self._engine
        r = provisional.apply(evaluate_notice(e.by_id[notice_id], prof, e.rg, today=getattr(e, "reference_date", None) or today_kst()))
        return e.auto_table.apply(r, prof) if getattr(e, "auto_table", None) else r

    def next_question(self, req: EligibilityRequest) -> dict | None:
        """지금 결과에서 답하면 '확인 필요'가 가장 많이 줄어드는 질문 하나(next_question.py). 물을 것이 없으면 None."""
        from .next_question import pick

        prof, memo = _profile_for_engine(req.profile), {}
        self._engine.query(prof, "", 1, req.include_closed, req.source, include_other_regions=req.include_other_regions,
                           individual=req.individual_filter, memo=memo)
        return pick(memo["shown"], prof, self._engine.rg, self._evaluate)

    def judge_notice(self, notice_id: str, profile: ApplicantProfile) -> EligibilityResponse:
        """사용자가 공고를 지목하면 검색 없이 그 공고만 판정한다(§7, 마감 여부와 관계없이)."""
        if notice_id not in self._engine.by_id:
            raise NoticeNotFound(notice_id)
        r = self._evaluate(notice_id, _profile_for_engine(profile))
        row = self._row(r, profile.model_dump(mode="json"))
        return EligibilityResponse(evaluated=1, candidates=int(r["verdict"] != "NOT_ELIGIBLE"), counts={r["verdict"]: 1},
                                   basic_met_count=int(row["basic_met"]), results=[row], input_layer=self._engine.input_layer)


@lru_cache(maxsize=1)
def _region_graph():
    from tools.graphrag.regions import RegionGraph

    return RegionGraph()


def region_from_question(text: str) -> str | None:
    """챗봇 질문에 시도가 하나만 나오면 그 시도 개념 ID(agent.graph.build_graph의 region_from_text). 없거나 여럿이면 None."""
    from tools.graphrag.region_filter import sidos_in_text

    found = sidos_in_text(text, _region_graph())
    return next(iter(found)) if len(found) == 1 else None


def region_label(region_id: str) -> str:
    """지역 개념 ID → 화면에 보일 이름(전체 이름이 있으면 그것). 지역 표를 못 읽으면 ID를 그대로 돌려준다(챗봇 입력 조건 요약)."""
    try:
        node = _region_graph().nodes.get(region_id) or {}
    except Exception:  # noqa: BLE001 - 이름 표시용이라 실패해도 ID로 보인다
        return region_id
    return node.get("full_name") or node.get("name") or region_id


def about_notice(chunks: list[dict], chars: int = 150) -> str:
    """공고가 누구에게 무엇을 지원하는지(공고 소개용). 기업마당 요약은 '☞ 대상', '☞ 지원'으로 나뉘어 있어 앞뒤를 하나씩 가져온다."""
    text = next((c["text"] for c in chunks if c["section"] in ("title_summary", "title_body")), "")
    body = text.partition("\n")[2]
    parts = [" ".join(re.sub(r"※.*", "", p).split()) for p in body.split("☞")[1:]] or [" ".join(body.split())]
    parts = [p if len(p) <= chars else p[:chars].rstrip() + "…" for p in parts if p]
    return " / ".join(parts if len(parts) < 2 else [f"대상: {parts[0]}", f"지원: {parts[-1]}"])


def judge_for_agent(service: EligibilityService):
    """에이전트가 쓰는 판정 함수(agent.graph.Judge). 에이전트는 api 패키지를 모르고 dict만 주고받는다.
    답에 쓰지 않는 조건 풀기 안내(relax_hints)는 계산하지 않는다.
    asks_fit: 내 조건에 맞는 공고를 달라는 질문인가. 이때 답 첫머리에 전체 판정 건수를 적는다.
    asked_values: 마감·금액을 말한 질문이면 공고별 마감일·최대 지원 금액(설명 모델에 넘긴다)."""
    from tools.graphrag import ask_limits
    from tools.graphrag.no_match import asks_fit

    local = isinstance(service, EngineEligibilityService)
    quick_judge = partial(service.judge, hints=False, fit_first=True) if local else service.judge

    def judge(profile: dict, question: str = "", top: int = 5, notice_id: str | None = None,
              include_closed: bool = False, search_for: str | None = None) -> dict:
        prof = ApplicantProfile(**{k: v for k, v in profile.items() if k in ApplicantProfile.model_fields})
        if notice_id:
            try:
                return service.judge_notice(notice_id, prof).model_dump()
            except NoticeNotFound:
                return {"evaluated": 0, "candidates": 0, "counts": {}, "results": []}
        extra = {"search_for": search_for} if local and search_for is not None else {}
        res = quick_judge(EligibilityRequest(profile=prof, question=question, top=top, include_closed=include_closed), **extra)
        out = {**res.model_dump(), "asks_fit": asks_fit(question), "limits": ""}
        if local:
            limits = ask_limits.parse(question, service._engine.reference_date)
            out["limits"] = limits.note
            for r in out["results"][:3]:  # 설명 모델이 보는 공고만
                r["about"] = about_notice(service._notice_chunks(r["notice_id"]))
            out["asked_values"] = {r["notice_id"]: v for r in out["results"] if (v := limits.values(r))}
        return out

    return judge
