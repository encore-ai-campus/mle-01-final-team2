"""'이것 하나만 답하면' 질문 고르기: 빈칸 수가 아니라 실제로 줄어드는 건수로 고르는지, 부풀리지 않는지 본다."""
from types import SimpleNamespace

from api.services import next_question as nq
from tools.graphrag.evaluator import SAT, UNK, UNSUPPORTED_REASON_PREFIX, CondResult, Profile

SEOUL, GN, SP = "REGION:1100000000", "REGION:1168000000", "REGION:1171000000"
RG = SimpleNamespace(nodes={SEOUL: {}, GN: {}, SP: {}, "REGION:2600000000": {}, "REGION:4100000000": {}})
REASON = {"age": "업력 미입력", "type": "신청자 유형 미입력", "region": "소재지 미입력. 확인할 수 있음", "gu": "시·군·구까지 입력", "read": "원문 확인"}


def result(nid, missing=()):
    """missing이 비면 기본 조건 충족, 있으면 기본 조건 확인 필요."""
    from tools.graphrag.evaluator import H3_REASON

    conds = [CondResult("ok", "x", SAT, "hard", "맞음"), CondResult("own", "other", UNK, "soft", f"{UNSUPPORTED_REASON_PREFIX}: 직접 확인", "직접 볼 조건")]
    conds += [CondResult(k, k, UNK, "hard", H3_REASON if k == "gu" else REASON[k]) for k in missing]
    return {"notice_id": nid, "verdict": "NEEDS_CHECK", "reasons": ["UNKNOWN_CONDITION"], "conditions": conds,
            "requirements": [{"req_id": c.cond_id, "status": c.status, "cond_ids": [c.cond_id]} for c in conds]}


def world(rules):
    """rules: 공고 → 프로필을 받아 남은 모름을 돌려주는 함수."""
    calls = []

    def judge(nid, p):
        calls.append(nid)
        return result(nid, rules[nid](p))
    return judge, calls


def ask(rules, **profile):
    judge, calls = world(rules)
    p = Profile(**profile)
    return nq.pick([judge(n, p) for n in rules], p, RG, judge), calls


def age(p):
    return () if p.business_age_years is not None or p.pre_founder else ("age",)


def kind(p):
    return () if p.applicant_type else ("type",)


def test_region_comes_first_without_a_promise():
    got, _ = ask({f"N{i}": lambda p: () if p.region else ("region", "age") for i in range(4)})
    assert got == {"field": "region", "notices": 4, "fewer": None}


def test_picks_the_question_that_really_settles_more():
    rules = {**{f"A{i}": age for i in range(4)}, **{f"T{i}": kind for i in range(6)}}
    got, _ = ask(rules, region=GN)
    assert got == {"field": "applicant_type", "notices": 6, "fewer": 6}


def test_blank_field_does_not_count_when_the_text_must_be_read_anyway():
    rules = {**{f"A{i}": age for i in range(3)}, **{f"R{i}": lambda p: ("read", *kind(p)) for i in range(20)}}
    got, _ = ask(rules, region=GN)
    assert got == {"field": "stage", "notices": 3, "fewer": 3}


def test_promise_is_the_worst_answer():
    """업력 딱 7년이면 두 공고가 정해지지 않는다 → '적어도'는 그 경우로 센다."""
    edge = lambda p: ("read",) if p.business_age_years == 7 else age(p)  # noqa: E731
    got, _ = ask({**{f"A{i}": age for i in range(4)}, "E1": edge, "E2": edge}, region=GN)
    assert got == {"field": "stage", "notices": 6, "fewer": 4}


def test_notices_that_fall_back_are_subtracted():
    """답 때문에 이미 정해졌던 공고가 확인 필요로 돌아가면 그만큼 뺀다(화면 숫자와 맞게)."""
    back = lambda p: ("read",) if p.applicant_type else ()  # noqa: E731
    rules = {**{f"T{i}": kind for i in range(6)}, "B1": back, "B2": back, **{f"A{i}": age for i in range(5)}}
    got, _ = ask(rules, region=GN)
    assert got == {"field": "stage", "notices": 5, "fewer": 5}  # 신청 대상은 6 - 2 = 4


def test_asks_nothing_when_little_would_change():
    got, calls = ask({"A": age, "B": age, **{f"R{i}": lambda p: ("read",) for i in range(9)}}, region=GN)
    assert got is None and len(calls) == 11  # 처음 판정 말고는 더 계산하지 않는다


def test_only_a_whole_sido_is_asked_for_its_parts():
    rules = {f"G{i}": lambda p: ("gu",) if p.region == SEOUL else () for i in range(3)}
    assert ask(rules, region=SEOUL)[0] == {"field": "region_detail", "notices": 3, "fewer": 3}
    assert nq._parts_of(SEOUL, RG) == [{"region": GN}, {"region": SP}] and nq._parts_of(GN, RG) == []


def test_answers_match_what_the_screen_can_send():
    from api.schemas.eligibility import ApplicantProfile, KeyQuestion

    fields = set(KeyQuestion.model_fields["field"].annotation.__args__)
    assert set(nq.answers()) | {"region", "region_detail"} == fields
    for _, values in nq.answers().values():
        for v in values:
            ApplicantProfile(**v)


def test_service_and_endpoint_use_the_shown_notices():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.dependencies import get_eligibility_service
    from api.dependencies.auth import get_current_user
    from api.routers.eligibility import router
    from api.services.eligibility import EngineEligibilityService

    seen = {}
    rules = {f"A{i}": age for i in range(3)}

    def query(prof, q, top, closed, source, **kw):
        seen.update(closed=closed, source=source, **{k: kw[k] for k in ("include_other_regions", "individual")})
        kw["memo"]["shown"] = [result(n, r(prof)) for n, r in rules.items()]

    svc = EngineEligibilityService.__new__(EngineEligibilityService)
    svc._engine = SimpleNamespace(query=query, rg=RG)
    svc._evaluate = lambda nid, p: result(nid, rules[nid](p))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_eligibility_service] = lambda: svc
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(user_id="u")
    r = TestClient(app).post("/api/eligibility/next-question", json={"profile": {"region": GN}, "source": "KSTARTUP"})
    assert r.status_code == 200 and r.json() == {"question": {"field": "stage", "notices": 3, "fewer": 3}}
    assert seen == {"closed": False, "source": "KSTARTUP", "include_other_regions": False, "individual": None}
