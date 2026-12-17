"""N-01 검색 개선(낱말 AND·띄어쓰기 무시·지역·마감 임박·정렬)과 N-04 비슷한 공고(GET /api/notices/{id}/related).

가짜 엔진에 실제 지역 계층(git에 있는 지역 코드표)을 붙여 돌린다. 데이터·DB 없이 돈다.
"""
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))
SEOUL, JEONBUK = "REGION:1100000000", "REGION:5200000000"


def n(nid, title, deadline, ids=(), hint=None, tags=(), org=None, cat=None, pub=None, gid=None, is_open=True, amt=None):
    return {"support_amount_max": amt, "notice_id": nid, "source": nid.split(":")[0], "title": title, "org": org, "category": cat, "deadline": deadline,
            "is_open": is_open, "region_concept_ids": list(ids), "region_scope_hint": hint, "region_tags_hint": list(tags),
            "published_at": pub, "related_group_id": gid, "fetched_at": "2026-11-29T00:00:00"}


class FakeEngine:
    def __init__(self):
        from tools.graphrag.regions import RegionGraph

        self.rg = RegionGraph()
        self.notices = [
            n("BIZINFO:1", "[서울] 청년창업 지원사업", "2026-12-05", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"], pub="2026-11-01", gid="RG:a",
              amt=30_000_000),
            n("BIZINFO:2", "[전북] 임실군 청년 창업 패키지", "2026-12-02", [JEONBUK], "SPECIFIC_SIDO_TAGGED", ["전북"], pub="2026-11-20"),
            n("KSTARTUP:3", "창업 도약 지원", "2026-12-30", ["REGION:NATIONWIDE"], org="창업진흥원", cat="청년", pub="2026-11-25",
              amt=100_000_000),
            n("BIZINFO:4", "수출 바우처", None, [], "ALL_SIDO_TAGGED", org="중진공", pub="2026-11-10", amt=50_000_000),
            n("BIZINFO:5", "[서울] 2차 청년창업 지원사업", "2026-11-20", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"], gid="RG:a",
              is_open=False),
            n("BIZINFO:6", "[서울] 3차 청년창업 지원사업", "2027-01-10", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"], pub="2026-10-01", gid="RG:a"),
        ]
        self.chunks = [{"chunk_id": "BIZINFO:4#eligibility_api:0", "notice_id": "BIZINFO:4", "section": "eligibility_api",
                        "origin": "API", "text": "청년 창업 기업"}]
        self.by_id = {x["notice_id"]: x for x in self.notices}

    def is_open(self, x):
        return x["is_open"]


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class TestNoticeSearch(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.dependencies import get_notice_service
        from api.main import create_app
        from api.services.notices import NoticeService

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        svc = NoticeService(FakeEngine(), raw={}, today="2026-11-29")
        app.dependency_overrides[get_notice_service] = lambda: svc
        self.c = TestClient(app)

    def test_public_notice_counts(self):
        """홈 공고 숫자는 로그인 없이 열리고, 같은 거르기의 목록 건수와 맞는다."""
        from api.core.config import Settings, get_settings

        self.c.app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="prod")
        r = self.c.get("/api/meta/notice-counts", params={"soon_days": 7})
        self.assertEqual(r.status_code, 200, r.text)
        # 모집 중 5건(BIZINFO:5 마감) 중 7일 안 마감은 BIZINFO:2(12-02)·BIZINFO:1(12-05)
        self.assertEqual(r.json()["counts"], {"open": 5, "soon": 2, "bizinfo": 4, "kstartup": 1, "all": 6})

    def get(self, **params):
        r = self.c.get("/api/notices", params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ids(self, **params):
        return [i["notice_id"] for i in self.get(**params)["items"]]

    def test_token_and_whitespace_insensitive(self):
        want = ["BIZINFO:2", "BIZINFO:1", "BIZINFO:6"]  # 마감 순
        self.assertEqual(self.ids(q="청년창업"), want)    # 붙여 쓴 검색어가 '청년 창업'도 찾는다
        self.assertEqual(self.ids(q="청년 창업"), ["BIZINFO:2", "BIZINFO:1", "KSTARTUP:3", "BIZINFO:6"])  # 3은 분야=청년
        self.assertEqual(self.ids(q="창업 청년"), self.ids(q="청년 창업"))  # 낱말 순서 무관
        self.assertEqual(self.ids(q="청년 수출"), [])

    def test_include_text_searches_eligibility_summary(self):
        self.assertNotIn("BIZINFO:4", self.ids(q="청년 창업"))
        self.assertIn("BIZINFO:4", self.ids(q="청년 창업", include_text=True))

    def test_relevance_sort(self):
        ids = self.ids(q="청년 창업", sort="relevance")
        self.assertEqual(ids[-1], "KSTARTUP:3")  # 제목에 없는 낱말(청년=분야)은 점수가 낮다

    def test_recent_sort(self):
        self.assertEqual(self.ids(sort="recent")[:3], ["KSTARTUP:3", "BIZINFO:2", "BIZINFO:4"])

    def test_sort_latest_alias_and_unknown_falls_back(self):
        self.assertEqual(self.ids(sort="latest"), self.ids(sort="recent"))
        self.assertEqual(self.ids(sort="nonsense"), self.ids())  # 422 대신 마감 순

    def test_more_sorts(self):
        self.assertEqual(self.ids(), ["BIZINFO:2", "BIZINFO:1", "KSTARTUP:3", "BIZINFO:6", "BIZINFO:4"])  # 마감 임박(상시는 뒤)
        self.assertEqual(self.ids(sort="amount"), ["KSTARTUP:3", "BIZINFO:4", "BIZINFO:1", "BIZINFO:2", "BIZINFO:6"])  # 금액 없으면 뒤(마감 순)
        self.assertEqual(self.ids(sort="organization"), ["BIZINFO:4", "KSTARTUP:3", "BIZINFO:2", "BIZINFO:1", "BIZINFO:6"])  # 가나다순(중진공·창업진흥원), 기관 모름은 뒤
        self.assertEqual(self.ids(sort="title"), ["BIZINFO:6", "BIZINFO:1", "BIZINFO:2", "BIZINFO:4", "KSTARTUP:3"])
        self.assertEqual(self.ids(sort="closing_last"), ["BIZINFO:6", "KSTARTUP:3", "BIZINFO:1", "BIZINFO:2", "BIZINFO:4"])
        self.assertEqual(self.get()["items"][1]["support_amount_max"], 30_000_000)

    def test_org_sort_ignores_legal_form_prefix(self):
        from api.services.notices import _org_key

        self.assertEqual(_org_key("(사)경기경영자총협회"), "경기경영자총협회")
        self.assertEqual(_org_key("재단법인 서울경제진흥원"), "서울경제진흥원")
        self.assertEqual(_org_key("(주)  가나"), "가나")
        self.assertEqual(_org_key(None), "")
        self.assertEqual(_org_key("㈜블루포인트파트너스"), "블루포인트파트너스")
        self.assertEqual(_org_key("㈔ 한국여성벤처협회"), "한국여성벤처협회")

    def test_page_and_total_follow_sort(self):
        body = self.get(sort="amount", size=2, page=2)
        self.assertEqual((body["total"], body["page"], body["size"]), (5, 2, 2))
        self.assertEqual([i["notice_id"] for i in body["items"]], ["BIZINFO:1", "BIZINFO:2"])
        self.assertEqual(self.get(size=2, page=4)["items"], [])  # 마지막 쪽 너머는 빈 목록

    def test_region_filter_keeps_national_and_unknown(self):
        body = self.get(region="REGION:1168000000")  # 강남구 → 서울
        ids = [i["notice_id"] for i in body["items"]]
        self.assertNotIn("BIZINFO:2", ids)
        self.assertEqual(set(ids), {"BIZINFO:1", "KSTARTUP:3", "BIZINFO:4", "BIZINFO:6"})
        self.assertEqual(body["excluded_other_region"], 1)

    def test_invalid_region(self):
        r = self.c.get("/api/notices", params={"region": "REGION:999"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (422, "INVALID_REGION"))

    def test_deadline_within_days(self):
        self.assertEqual(self.ids(deadline_within_days=7), ["BIZINFO:2", "BIZINFO:1"])  # 12-02(D-3), 12-05(D-6)

    def test_card_fields(self):
        items = {i["notice_id"]: i for i in self.get()["items"]}
        self.assertEqual((items["BIZINFO:2"]["region_label"], items["BIZINFO:2"]["region_scope"], items["BIZINFO:2"]["d_day"]),
                         ("전북", "SIDO", 3))
        self.assertEqual((items["KSTARTUP:3"]["region_label"], items["BIZINFO:4"]["region_label"]), ("전국", "전국"))
        self.assertEqual((items["BIZINFO:4"]["d_day"], items["BIZINFO:1"]["related_group_id"]), (None, "RG:a"))
        self.assertEqual((items["BIZINFO:2"]["published_at"], items["BIZINFO:2"]["target"]), ("2026-11-20", None))

    def test_related(self):
        r = self.c.get("/api/notices/BIZINFO:1/related")
        self.assertEqual(r.status_code, 200)
        b = r.json()
        self.assertEqual((b["related_group_id"], b["total"]), ("RG:a", 2))
        self.assertEqual([i["notice_id"] for i in b["items"]], ["BIZINFO:6", "BIZINFO:5"])  # 모집 중 먼저, 마감 보관은 뒤
        self.assertEqual(self.c.get("/api/notices/BIZINFO:1").json()["related_count"], 2)

    def test_related_none_and_404(self):
        b = self.c.get("/api/notices/BIZINFO:4/related").json()
        self.assertEqual((b["related_group_id"], b["items"], b["total"]), (None, [], 0))
        self.assertEqual(self.c.get("/api/notices/X:1/related").status_code, 404)

    def test_related_login_required(self):
        from api.core.config import Settings, get_settings

        self.c.app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local")
        self.assertEqual(self.c.get("/api/notices/BIZINFO:1/related").status_code, 401)


if __name__ == "__main__":
    unittest.main()


class TestSupportAmount(unittest.TestCase):
    """지원 금액 어림(tools/graphrag/amount.py). 목록 정렬·카드 표시용."""

    def test_units(self):
        from tools.graphrag.amount import parse_max_won

        self.assertEqual(parse_max_won("지원 한도 : 1회 참가 비용 최대 600만원"), 6_000_000)
        self.assertEqual(parse_max_won("최대 1억 5천만원 지원"), 150_000_000)
        self.assertEqual(parse_max_won("1.5억원 이내"), 150_000_000)
        self.assertEqual(parse_max_won("기업당 3,000만원\n교육비 200만원"), 30_000_000)

    def test_skips_non_support_money(self):
        from tools.graphrag.amount import parse_max_won

        self.assertIsNone(parse_max_won("매출액 10억원 이하 기업"))
        self.assertIsNone(parse_max_won("기업당 50만원 자부담"))
        self.assertEqual(parse_max_won("총 예산 50억원\n기업당 최대 2천만원"), 20_000_000)
        self.assertIsNone(parse_max_won("200억원 이내"))  # 100억 이상은 총액으로 본다
        self.assertIsNone(parse_max_won(None))

    def test_monthly_and_changed_amounts(self):
        """2026-12-14 표본 50건 점검에서 틀린 꼴: 월 금액(기간을 곱한다), '→'로 바뀐 금액(뒤 값)."""
        from tools.graphrag.amount import parse_max_won

        self.assertEqual(parse_max_won("1년간 기업지원금 지원(월 60만원x12개월)"), 7_200_000)
        self.assertEqual(parse_max_won("인건비 월 100만 원, 최대 10개월(총 1,000만 원 한도)"), 10_000_000)
        self.assertEqual(parse_max_won("기업 운영비 월 23만원 지원"), 230_000)  # 기간이 없으면 곱하지 않는다
        self.assertEqual(parse_max_won("연 500만원 이내(월 50만원 한도)"), 5_000_000)
        self.assertEqual(parse_max_won("업체당 대출한도 최대 1억원 이내→대출한도 1천만원 이내로 변경됨"), 10_000_000)
        self.assertEqual(parse_max_won("12개월 동안 최대 300만원"), 3_000_000)  # 월 금액이 아니면 곱하지 않는다
        self.assertEqual(parse_max_won("월 최대 56시간(577,920원) → 월단위 지급"), 577_920)  # 화살표 뒤에 금액이 없으면 그대로

    def test_supported_cost_items(self):
        """수수료·보험료·참가비 같은 말이 있어도 그 비용을 '지원'하는 줄의 상한 금액은 읽는다(2026-12-14)."""
        from tools.graphrag.amount import parse_max_won

        self.assertEqual(parse_max_won("전년도 카드매출액의 0.4% 지원(업체당 최저 5만원 최대 40만원 이내)"), 400_000)
        self.assertEqual(parse_max_won("수출보증보험료 100%(업체당 연간 25만원) 지원"), 250_000)
        self.assertEqual(parse_max_won("기술평가 수수료 90% 지원(최대 1,350만원/건당)"), 13_500_000)
        self.assertEqual(parse_max_won("참가비용 지원(최대 2,500천원)"), 2_500_000)
        self.assertEqual(parse_max_won("수수료, 시험비 등 기업당 300 ~ 500만원 범위내 지원"), 5_000_000)
        self.assertIsNone(parse_max_won("매출액 50억원 이하 기업 대상 지원"))  # 자격 기준 금액은 읽지 않는다
        self.assertIsNone(parse_max_won("참가비 10만원 납부"))  # 지원을 말하지 않으면 읽지 않는다

    def test_body_fallback(self):
        from tools.graphrag.amount import support_amount

        body = "부산 소재 중소기업 대상\n기업당 최대 1,500만원 지원\n매출액 100억원 이하"
        self.assertEqual(support_amount(None, body), 15_000_000)
        self.assertEqual(support_amount("최대 300만원", body), 3_000_000)  # 지원 내용이 있으면 그것만
        self.assertIsNone(support_amount(None, "공고일 현재 2억원 투자 실적 보유"))  # 지원을 말하는 줄이 아니면 안 읽는다
