"""N-01 검색 개선(낱말 AND·띄어쓰기 무시·지역·마감 임박·정렬)과 N-04 비슷한 공고(GET /api/notices/{id}/related).

가짜 엔진에 실제 지역 계층(git에 있는 지역 코드표)을 붙여 돌린다. 데이터·DB 없이 돈다.
"""
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))
SEOUL, JEONBUK = "REGION:1100000000", "REGION:5200000000"


def n(nid, title, deadline, ids=(), hint=None, tags=(), org=None, cat=None, pub=None, gid=None, is_open=True):
    return {"notice_id": nid, "source": nid.split(":")[0], "title": title, "org": org, "category": cat, "deadline": deadline,
            "is_open": is_open, "region_concept_ids": list(ids), "region_scope_hint": hint, "region_tags_hint": list(tags),
            "published_at": pub, "related_group_id": gid, "fetched_at": "2026-11-29T00:00:00"}


class FakeEngine:
    def __init__(self):
        from tools.graphrag.regions import RegionGraph

        self.rg = RegionGraph()
        self.notices = [
            n("BIZINFO:1", "[서울] 청년창업 지원사업", "2026-12-05", [SEOUL], "SPECIFIC_SIDO_TAGGED", ["서울"], pub="2026-11-01", gid="RG:a"),
            n("BIZINFO:2", "[전북] 임실군 청년 창업 패키지", "2026-12-02", [JEONBUK], "SPECIFIC_SIDO_TAGGED", ["전북"], pub="2026-11-20"),
            n("KSTARTUP:3", "창업 도약 지원", "2026-12-30", ["REGION:NATIONWIDE"], org="창업진흥원", cat="청년", pub="2026-11-25"),
            n("BIZINFO:4", "수출 바우처", None, [], "ALL_SIDO_TAGGED", org="중진공", pub="2026-11-10"),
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
