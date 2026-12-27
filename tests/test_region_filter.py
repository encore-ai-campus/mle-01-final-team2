"""지역 검색 필터(결정 C-6 ②, tools/graphrag/region_filter.py)와 엔진 query·판정 API의 다른 지역 공고 처리.

판정(verdict)은 바꾸지 않고, 프로필 지역과 다른 특정 시도 공고만 목록에서 뺀다(또는 include_other_regions면 맨 뒤로).
지역 코드표(data/사전/지역_코드표.csv)·묶음 사전(data/ref/region_groups.json)은 git에 있다.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.graphrag.regions import RegionGraph  # noqa: E402

RG = RegionGraph()
SEOUL, GANGNAM, JEONBUK, GYEONGBUK, DAEGU = ("REGION:1100000000", "REGION:1168000000", "REGION:5200000000",
                                            "REGION:4700000000", "REGION:2700000000")


def notice(nid, title, ids=(), hint=None, tags=(), source="BIZINFO"):
    return {"notice_id": nid, "source": source, "title": title, "org": None, "region_concept_ids": list(ids),
            "region_scope_hint": hint, "region_tags_hint": list(tags), "conditions": [], "is_open": True, "deadline": "2026-12-20",
            "apply_status_kind": "DATE_RANGE", "text_requirements": "unparsed", "detail_url": "u", "fetched_at": "2026-11-29T00:00:00"}


NOTICES = [
    notice("B:1", "[전북] 임실군 착한가격업소 모집", [JEONBUK], "SPECIFIC_SIDO_TAGGED", ["전북"]),
    notice("B:2", "[서울] 강남구 청년 창업 지원", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"]),
    notice("B:3", "2026년 수출 바우처", [], "ALL_SIDO_TAGGED", ["서울", "부산"]),
    notice("B:4", "[대구ㆍ경북] 공동 지원사업", [], "SPECIFIC_SIDO_TAGGED", ["대구", "경북"]),
    notice("B:5", "지역 정보 없는 공고"),
    notice("B:6", "[광주] 기술 지원(전 시도 태그지만 머리표는 광주)", ["REGION:1200000000"], "ALL_SIDO_TAGGED", ["서울", "광주"]),
    notice("K:7", "경북 창업 지원", [GYEONGBUK], source="KSTARTUP"),
    notice("K:8", "전국 창업 지원", ["REGION:NATIONWIDE"], source="KSTARTUP"),
]


class TestRegionFilter(unittest.TestCase):
    def test_sido_of_sigungu_and_group(self):
        from tools.graphrag.region_filter import sido_of

        self.assertEqual(sido_of(GANGNAM, RG), {SEOUL})
        self.assertEqual(sido_of(SEOUL, RG), {SEOUL})
        self.assertEqual(sido_of(RG.resolve_abbr("광주"), RG), {"REGION:1200000000"})  # 광주(구) 묶음 → 전남광주 통합시
        self.assertEqual(sido_of("REGION:NATIONWIDE", RG), set())

    def test_notice_region_scope(self):
        from tools.graphrag.region_filter import region_label

        by = {n["notice_id"]: n for n in NOTICES}
        self.assertEqual(region_label(by["B:1"], RG)[:2], ("SIDO", "전북"))
        self.assertEqual(region_label(by["B:3"], RG)[:2], ("NATIONWIDE", "전국"))
        self.assertEqual(region_label(by["B:4"], RG)[1], "대구·경북")
        self.assertEqual(region_label(by["B:5"], RG)[:2], ("UNKNOWN", None))
        self.assertEqual(region_label(by["B:6"], RG)[0], "SIDO")  # 제목 머리표가 전 시도 태그보다 앞선다
        self.assertEqual(region_label(by["K:8"], RG)[0], "NATIONWIDE")

    def test_title_tag_must_be_all_sido(self):
        from tools.graphrag.region_filter import title_sidos

        self.assertEqual(title_sidos("[호남권] 공동 사업", RG), set())
        self.assertEqual(title_sidos("[한양대학교] 창업 강좌", RG), set())
        self.assertEqual(title_sidos("[대구ㆍ경북] 공동", RG), {DAEGU, GYEONGBUK})

    def test_venue_notice_is_maybe_not_other(self):
        from tools.graphrag.region_filter import is_maybe_other_region, is_other_region, is_venue_notice

        seoul = {SEOUL}
        tour = notice("B:9", "[전북] 2026년 군산시 단체관광객 유치 여행사 인센티브 지원사업 공고", [JEONBUK], "SPECIFIC_SIDO_TAGGED", ["전북"])
        move_in = notice("K:9", "2026년 청주미래누리터 입주기업 모집공고", ["REGION:4300000000"], source="KSTARTUP")
        local = notice("B:10", "[제주] 2026년 하반기 도내 여행사 대상 단체 관광객 유치 지원 공고", ["REGION:5000000000"], "SPECIFIC_SIDO_TAGGED", ["제주"])
        tenant = notice("B:11", "[울산] 울산테크노파크 입주기업 경영 멘토링 지원 기업 모집", ["REGION:3100000000"], "SPECIFIC_SIDO_TAGGED", ["울산"])
        for n in (tour, move_in):
            self.assertTrue(is_venue_notice(n))
            self.assertFalse(is_other_region(n, seoul, RG))
            self.assertTrue(is_maybe_other_region(n, seoul, RG))  # 빼지 않고 '⚠ 지역 확인'
        for n in (local, tenant):  # 그 지역 업체·이미 입주한 기업 대상은 그대로 다른 지역
            self.assertFalse(is_venue_notice(n))
            self.assertTrue(is_other_region(n, seoul, RG))

    def test_is_other_region(self):
        from tools.graphrag.region_filter import is_other_region

        kept = [n["notice_id"] for n in NOTICES if not is_other_region(n, {SEOUL}, RG)]
        self.assertEqual(kept, ["B:2", "B:3", "B:5", "K:8"])
        self.assertFalse(any(is_other_region(n, set(), RG) for n in NOTICES))  # 사용자 시도 모름 → 거르지 않음


def fake_engine(notices=None):
    """데이터 적재 없이 Engine.query를 돌리는 최소 엔진."""
    from tools.graphrag.engine import Engine
    from tools.graphrag.search import BM25

    e = Engine.__new__(Engine)
    from datetime import date
    e._live, e._as_of = False, date(2026, 11, 29)
    e.rg, e.notices, e.input_layer = RG, [dict(n) for n in (notices or NOTICES)], "cleaned"
    e.by_id = {n["notice_id"]: n for n in e.notices}
    e.chunks = [{"chunk_id": f"{n['notice_id']}#title:0", "notice_id": n["notice_id"], "section": "title_body", "origin": "API",
                 "text": n["title"] + " 창업 지원"} for n in e.notices]
    e.bm25 = BM25(e.chunks)
    e.refresh_duplicates()
    return e


class TestEngineQuery(unittest.TestCase):
    def setUp(self):
        from tools.graphrag.evaluator import Profile

        self.e, self.P = fake_engine(), Profile

    def test_seoul_profile_excludes_other_sido(self):
        res = self.e.query(self.P(region=GANGNAM), "", top=50)
        ids = [r["notice_id"] for r in res["results"]]
        self.assertEqual(sorted(ids), ["B:2", "B:3", "B:5", "K:8"])
        rf = res["region_filter"]
        self.assertEqual((rf["applied"], rf["user_sido_label"], rf["excluded_other_region"]), (True, "서울", 4))
        self.assertEqual(res["evaluated"], 4)

    def test_full_list_keeps_not_eligible_last_and_still_excludes_other_sido(self):
        base = self.e.evaluate_all
        # B:2(서울)를 조건 미충족으로 만든다: full_list면 목록 맨 뒤에 남고, 아니면 빠진다
        self.e.evaluate_all = lambda prof, closed=False: [{**x, "verdict": "NOT_ELIGIBLE"} if x["notice_id"] == "B:2" else x
                                                           for x in base(prof, closed)]
        res = self.e.query(self.P(region=GANGNAM), "", top=50, full_list=True)
        ids = [r["notice_id"] for r in res["results"]]
        self.assertEqual(sorted(ids), ["B:2", "B:3", "B:5", "K:8"])  # 다른 시도 공고는 예전처럼 뺀다(C-6)
        self.assertEqual(ids[-1], "B:2")  # 조건 미충족은 맨 뒤
        self.assertEqual(res["region_filter"]["excluded_other_region"], 4)
        self.assertEqual(res["candidates"], 3)  # 후보 수에 조건 미충족은 세지 않는다
        self.assertNotIn("B:2", [r["notice_id"] for r in self.e.query(self.P(region=GANGNAM), "", top=50)["results"]])

    def test_include_other_regions_ranks_last_and_marks(self):
        res = self.e.query(self.P(region=SEOUL), "창업", top=50, include_other_regions=True)
        flags = [r["other_region"] for r in res["results"]]
        self.assertEqual(flags, sorted(flags))  # False(같은 지역)가 모두 앞
        self.assertTrue(any(flags))
        self.assertEqual(res["region_filter"]["excluded_other_region"], 0)
        self.assertEqual(res["region_filter"]["other_region"], 4)

    def test_verdicts_unchanged_by_filter(self):
        a = {r["notice_id"]: r["verdict"] for r in self.e.query(self.P(region=SEOUL), "", top=50, include_other_regions=True)["results"]}
        b = {r["notice_id"]: r["verdict"] for r in self.e.query(self.P(region=SEOUL), "", top=50)["results"]}
        self.assertTrue(b and all(a[k] == v for k, v in b.items()))

    def test_no_region_no_filter(self):
        res = self.e.query(self.P(), "", top=50)
        self.assertEqual((len(res["results"]), res["region_filter"]["applied"]), (len(NOTICES), False))


class TestRegionOnlyQuestion(unittest.TestCase):
    """"서울 지역 지원사업 알려줘"처럼 지역 말고 주제가 없는 질문은 그 지역 공고를 먼저 보인다(2026-12-27)."""

    def setUp(self):
        from tools.graphrag.evaluator import Profile

        nation = [notice(f"N:{i}", "2026년 지역 지원사업 지역 지원사업 공고", [], "ALL_SIDO_TAGGED") for i in range(6)]
        seoul = [notice(f"S:{i}", f"[서울] {t}", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"]) for i, t in
                 enumerate(["강남구 온라인 홍보관 모집", "디지털 전환", "판로 개척", "물류비"])]
        self.e, self.P = fake_engine(nation + seoul + NOTICES[:1]), Profile

    def ids(self, question, top=5, region=SEOUL):
        return [r["notice_id"] for r in self.e.query(self.P(region=region), question, top=top)["results"]]

    def test_named_region_comes_first(self):
        for q in ("서울 지역 지원사업 알려줘", "서울 지원사업 추천해줘", "서울시 공고 보여줘"):
            with self.subTest(q=q):
                got = self.ids(q)
                self.assertEqual(set(got[:4]), {"S:0", "S:1", "S:2", "S:3"})
                self.assertTrue(got[4].startswith("N:"))  # 남는 자리는 전국 공고
                self.assertNotIn("B:1", self.ids(q, top=50))  # 다른 시도 공고는 그대로 뺀다

    def test_title_with_the_region_goes_before_tag_only(self):
        """지역 태그만 서울인 공고보다 제목에 서울이 적힌 공고가 먼저다."""
        for n in self.e.notices:
            if n["notice_id"] in ("N:0", "N:1"):
                n.update(region_concept_ids=[SEOUL], region_scope_hint="SPECIFIC_SIDO_TAGGED", region_tags_hint=["서울"])
        self.e.by_id = {n["notice_id"]: n for n in self.e.notices}
        got = self.ids("서울 지역 지원사업 알려줘", top=6)
        self.assertEqual((set(got[:4]), set(got[4:])), ({"S:0", "S:1", "S:2", "S:3"}, {"N:0", "N:1"}))

    def test_other_questions_keep_old_order(self):
        # 지역을 말하지 않은 질문과 주제가 있는 질문은 예전 규칙(관련도 하한·절반까지) 그대로다
        qs = ("지역 지원사업 알려줘", "서울 창업 지원사업 알려줘", "내 조건에 맞는 공고 찾아줘", "부산 지역 지원사업 알려줘", "")
        now = [self.ids(q) for q in qs]
        with mock.patch("tools.graphrag.engine.sidos_in_text", return_value=set()):  # 새 규칙을 끈 순서
            self.assertEqual(now, [self.ids(q) for q in qs])


class TestEligibilityService(unittest.TestCase):
    def service(self, notices):
        from api.services.eligibility import EngineEligibilityService
        from tools.graphrag.search import BM25

        s = EngineEligibilityService.__new__(EngineEligibilityService)
        e = fake_engine()
        e.notices = [dict(n) for n in NOTICES if n["notice_id"] in notices]
        e.by_id = {n["notice_id"]: n for n in e.notices}
        e.chunks = [c for c in e.chunks if c["notice_id"] in notices]
        e.bm25 = BM25(e.chunks)
        s._engine, s.retriever, s._chunks_by = e, None, None
        return s

    def test_full_list_api_compact_rows(self):
        from api.schemas.eligibility import ApplicantProfile, EligibilityRequest

        s = self.service({"B:1", "B:2", "K:8"})
        out = s.judge(EligibilityRequest(profile=ApplicantProfile(region=SEOUL), top=2000, full_list=True))
        self.assertEqual({r.notice_id for r in out.results}, {"B:2", "K:8"})  # 전북 공고는 뺀다
        self.assertEqual(out.excluded_other_region, 1)
        for r in out.results:  # 목록용으로 줄인다
            self.assertEqual((r.requirements, r.unparsed_text), ([], []))
            self.assertTrue(all(c.evidence == "" and c.path is None for c in r.conditions))

    def test_full_list_only_not_eligible_still_gets_relax_hints(self):
        from api.schemas.eligibility import ApplicantProfile, EligibilityRequest

        s = self.service({"B:2"})
        base = s._engine.evaluate_all
        s._engine.evaluate_all = lambda prof, closed=False: [{**x, "verdict": "NOT_ELIGIBLE"} for x in base(prof, closed)]
        out = s.judge(EligibilityRequest(profile=ApplicantProfile(region=SEOUL), top=2000, full_list=True))
        self.assertEqual([r.verdict for r in out.results], ["NOT_ELIGIBLE"])  # 목록엔 미충족 1건, 검토할 공고는 0건
        self.assertEqual(out.candidates, 0)
        self.assertIn("NO_MATCH", out.reason_codes)

    def test_relax_hint_include_other_regions(self):
        from api.schemas.eligibility import ApplicantProfile, EligibilityRequest

        s = self.service({"B:1"})  # 전북 공고뿐인데 서울 프로필
        out = s.judge(EligibilityRequest(profile=ApplicantProfile(region=SEOUL)))
        self.assertEqual(out.results, [])
        self.assertEqual((out.region_filter["excluded_other_region"], out.excluded_other_region), (1, 1))
        fields = [h["field"] for h in out.relax_hints]
        self.assertIn("include_other_regions", fields)
        self.assertIn("region", fields)  # 지역을 비우면 필터가 꺼져 후보가 생긴다
        again = s.judge(EligibilityRequest(profile=ApplicantProfile(region=SEOUL), include_other_regions=True))
        self.assertEqual(([r.notice_id for r in again.results], again.results[0].other_region), (["B:1"], True))
        self.assertEqual(again.results[0].region_label, "전북")


class TestSidosInText(unittest.TestCase):
    """챗봇 질문의 시도(2026-12-02). 이름 뒤에 행정 단위·조사만 오면 시도로 본다."""

    def test_finds_sido_in_question(self):
        from tools.graphrag.region_filter import sidos_in_text

        cases = {"서울에서 예비창업자가 신청할 수 있는 지원사업 알려줘": {SEOUL}, "서울시 청년 창업": {SEOUL},
                 "서울특별시 소재 기업": {SEOUL}, "대구광역시 공고": {DAEGU}, "경북 지역 공고 있어?": {GYEONGBUK},
                 "경기도에서 창업했어": {"REGION:4100000000"}, "광주 창업 지원": {"REGION:1200000000"},
                 "전라남도 공고": {"REGION:1200000000"}, "전북 사업장": {JEONBUK}}
        for q, want in cases.items():
            self.assertEqual(sidos_in_text(q, RG), want, q)

    def test_ignores_words_that_only_contain_a_sido_name(self):
        from tools.graphrag.region_filter import sidos_in_text

        for q in ["서울대 출신 창업자", "부산대학교 창업 동아리", "경기 침체로 매출이 줄었어", "디지털 대전환 지원", "전국 공고 알려줘",
                  "청년 창업 지원 찾아줘"]:
            self.assertEqual(sidos_in_text(q, RG), set(), q)

    def test_question_with_two_sidos_gives_no_single_region(self):
        from api.services.eligibility import region_from_question

        self.assertEqual(region_from_question("서울이나 경기도 공고"), None)
        self.assertEqual(region_from_question("서울에서 창업"), SEOUL)
        self.assertIsNone(region_from_question("지원사업 알려줘"))


ALL_TAGS = ["서울", "부산", "대구", "인천", "전남광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남", "전북", "경북", "경남", "제주"]
MAYBE = [
    notice("M:1", "2026년 청년창업가 정주여건 지원(대구 AI 활용 청년 기술창업)", [DAEGU], "ALL_SIDO_TAGGED", ALL_TAGS),
    notice("M:2", "2026년 수출 바우처(전국)", [DAEGU], "ALL_SIDO_TAGGED", ALL_TAGS),  # 제목에 지역 없음 → 전국 그대로
    notice("M:3", "2026년 3차 서울테크노파크 수요기술조사", [SEOUL], "ALL_SIDO_TAGGED", ALL_TAGS),  # "서울테크노파크"는 지역명 아님
    notice("M:4", "서울 청년 창업 지원", [SEOUL], "ALL_SIDO_TAGGED", ALL_TAGS),
]


class TestMaybeRegional(unittest.TestCase):
    """전 시도 태그지만 제목·주관 기관이 같은 시도인 공고는 빼지 않고 뒤로 보내며 표시(2026-12-02 사용자 결정·팀 검토 전)."""

    def test_maybe_regional_sidos(self):
        from tools.graphrag.region_filter import is_maybe_other_region, maybe_regional_sidos

        self.assertEqual([maybe_regional_sidos(n, RG) for n in MAYBE], [{DAEGU}, set(), set(), {SEOUL}])
        self.assertEqual([n["notice_id"] for n in MAYBE if is_maybe_other_region(n, {SEOUL}, RG)], ["M:1"])
        self.assertFalse(any(is_maybe_other_region(n, set(), RG) for n in MAYBE))  # 사용자 시도 모름 → 표시 없음
        self.assertEqual(maybe_regional_sidos(NOTICES[1], RG), set())  # 특정 시도 공고는 기존 거르기 대상

    def test_unknown_org_region_uses_title_only(self):
        """주관 기관 시도를 모르면(중기부 등) 제목 시도만 본다(2026-12-02 넓힘). 기관 시도가 있는데 제목과 다르면 그대로 아님."""
        from tools.graphrag.region_filter import is_maybe_other_region, maybe_regional_sidos

        jeonnam = notice("M:5", "2026년 전남 창업BuS 프로그램 창업기업 모집 공고", [], "ALL_SIDO_TAGGED", ALL_TAGS)
        self.assertEqual(maybe_regional_sidos(jeonnam, RG), {"REGION:1200000000"})
        self.assertTrue(is_maybe_other_region(jeonnam, {SEOUL}, RG))
        self.assertEqual(maybe_regional_sidos(notice("M:6", "수출 바우처", [], "ALL_SIDO_TAGGED", ALL_TAGS), RG), set())
        self.assertEqual(maybe_regional_sidos(notice("M:7", "서울 청년 창업", [DAEGU], "ALL_SIDO_TAGGED", ALL_TAGS), RG), set())
        # 제목 속 "○○창조경제혁신센터"도 그 시도(테크노파크는 아님)
        dj = notice("M:8", "2026년 Startup:D 창업 BuS 참가자 사전 모집 공고(대전창조경제혁신센터)", [], "ALL_SIDO_TAGGED", ALL_TAGS)
        self.assertEqual(maybe_regional_sidos(dj, RG), {"REGION:3000000000"})

    def test_kstartup_nationwide_uses_title(self):
        """K-Startup 전국 공고도 제목 시도로 표시(2026-12-02 넓힘). 특정 시도 공고·제목에 지역 없는 공고는 그대로."""
        from tools.graphrag.region_filter import is_maybe_other_region, maybe_regional_sidos

        nw = ["REGION:NATIONWIDE"]
        tips = notice("K:9", "대전 팁스타운 26년 제3차 팁스아카데미", nw, source="KSTARTUP")
        self.assertEqual(maybe_regional_sidos(tips, RG), {"REGION:3000000000"})
        self.assertTrue(is_maybe_other_region(tips, {SEOUL}, RG))
        self.assertEqual(maybe_regional_sidos(notice("K:10", "2026 Station C 성장자립지원", nw, source="KSTARTUP"), RG), set())
        self.assertEqual(maybe_regional_sidos(NOTICES[7], RG), set())  # K:8 "전국 창업 지원"
        self.assertEqual(maybe_regional_sidos(notice("K:11", "서울테크노파크 수요조사", nw, source="KSTARTUP"), RG), set())

    def test_engine_keeps_but_ranks_last_and_labels(self):
        from tools.graphrag.evaluator import Profile

        e = fake_engine(MAYBE)
        res = e.query(Profile(region=SEOUL), "창업", top=50)
        ids = [r["notice_id"] for r in res["results"]]
        self.assertEqual(sorted(ids), ["M:1", "M:2", "M:3", "M:4"])  # 빼지 않는다
        self.assertEqual(ids[-1], "M:1")
        self.assertEqual({r["notice_id"]: r["maybe_other_region"] for r in res["results"]},
                         {"M:1": "대구", "M:2": None, "M:3": None, "M:4": None})
        self.assertEqual(res["region_filter"]["maybe_other_region"], 1)
        no_q = e.query(Profile(region=SEOUL), "", top=50)
        self.assertEqual(no_q["results"][-1]["notice_id"], "M:1")
        daegu = e.query(Profile(region=DAEGU), "창업", top=50)
        self.assertEqual({r["notice_id"] for r in daegu["results"] if r["maybe_other_region"]}, {"M:4"})  # 대구 사용자에겐 서울 공고가 표시



class TestSearchUsesContentWords(unittest.TestCase):
    def test_region_and_filler_words_do_not_boost(self):
        """검색은 질문의 내용 낱말로만(2026-12-02). '서울에서 … 지원사업 알려줘'의 서울·지원사업이 '서울 소재'를 되풀이하는 공고를 끌어올리지 않는다."""
        from tools.graphrag.evaluator import Profile

        e = fake_engine([notice("S:1", "[서울] 서울 소재 서울시 수출기업 물류지원금 지원사업", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"]),
                         notice("S:2", "예비창업자 육성 프로그램 모집", ["REGION:NATIONWIDE"], source="KSTARTUP")])
        res = e.query(Profile(region=SEOUL), "서울에서 예비창업자가 신청할 수 있는 지원사업 알려줘", top=2)
        self.assertEqual(res["results"][0]["notice_id"], "S:2")


class TestLocalFirst(unittest.TestCase):
    def test_relevant_same_region_notices_come_first(self):
        """같은 시도 전용 공고는 관련도가 1위의 절반 이상이면 전국 공고보다 먼저(2026-12-02). 시도 모르면 그대로."""
        from tools.graphrag.evaluator import Profile

        ns = [notice("N:1", "청년 프로그램 청년 프로그램 모집", ["REGION:NATIONWIDE"], source="KSTARTUP"),
              notice("S:2", "[서울] 청년 프로그램 모집", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"]),
              notice("S:3", "[서울] 물류비 바우처", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"])]
        e = fake_engine(ns)
        ids = [r["notice_id"] for r in e.query(Profile(region=SEOUL), "청년 프로그램", top=3)["results"]]
        self.assertEqual(ids[:2], ["S:2", "N:1"])
        self.assertNotIn("S:3", ids[:2])  # 관련 적은 지역 공고는 올리지 않는다
        no_region = [r["notice_id"] for r in e.query(Profile(), "청년 프로그램", top=3)["results"]]
        self.assertEqual(no_region[0], "N:1")

if __name__ == "__main__":
    unittest.main()
