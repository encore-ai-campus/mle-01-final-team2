"""회사명으로 조건 채우기(/api/company-info, api/services/company_info.py) 시험. 외부 API는 부르지 않는다. 회사는 지어낸 이름이다.

실행: python -m unittest tests.test_company_api -v
"""
import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.core.config import Settings, get_settings  # noqa: E402
from api.core.ratelimit import RequestLimiter  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import company  # noqa: E402
from api.services import company_info as ci  # noqa: E402
from tools.graphrag.regions import RegionGraph  # noqa: E402

KEY = "test-key-value"


def row(name="가나산업(주)", crno="1", last="20260101", **over) -> dict:
    return {"corpNm": name, "crno": crno, "enpBsadr": "서울특별시 강남구 가나로 1 2층", "enpEstbDt": "20200302", "enpEmpeCnt": "12", "smenpYn": "Y",
            "sicNm": "전자부품 제조업", "lastOpegDt": last, "enpRprFnm": "대표이름", "enpTlno": "전화번호", "bzno": "사업자번호", **over}


def client(body, status=200):
    return httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(status, json=body)))


def ok(*rows):
    return {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": list(rows)}}}}


class CompanyInfoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def test_region_from_address(self):
        for address, want in (("서울특별시 강남구", "REGION:1168000000"), ("강원도 춘천시", "REGION:5111000000"), ("서울특별시 없는구", "REGION:1100000000"),
                              ("어디인지 모름", None), (None, None)):
            self.assertEqual(ci.region_of(address, self.rg), want, address)

    def test_newest_row_exact_name_first_and_no_personal_fields(self):
        rows = [row("가나산업개발", crno="2"), row(last="20240101", enpEmpeCnt="3"), row(last="20260101"), row(crno="3", enpEmpeCnt="0", enpEstbDt="", smenpYn="")]
        out = ci.search("가나산업", KEY, self.rg, client(ok(*rows)))
        self.assertEqual([c["name"] for c in out], ["가나산업(주)", "가나산업(주)", "가나산업개발"])
        self.assertIn(12, [c["employees"] for c in out[:2]])  # 옛 행(3명)이 아니다
        unknown = next(c for c in out if c["employees"] is None)
        self.assertEqual((unknown["established_on"], unknown["is_sme"]), (None, None))  # 모르는 값을 지어내지 않는다
        for secret in ("대표이름", "전화번호", "사업자번호", "가나로"):
            self.assertNotIn(secret, str(out))

    def test_empty_and_errors(self):
        self.assertEqual(ci.search("없음", KEY, self.rg, client({"response": {"header": {"resultCode": "00"}, "body": {"items": ""}}})), [])
        denied = {"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"returnReasonCode": "30"}}}  # 활용신청 전 실제 응답 모양(2026-12-27 확인)
        for body, status, want in ((denied, 403, "KEY"), ({"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"returnReasonCode": "22"}}}, 200, "QUOTA"),
                                   ({"response": {"header": {"resultCode": "99"}}}, 200, "UNAVAILABLE")):
            with self.assertLogs("jiwongak.company", logging.WARNING) as logs, self.assertRaises(ci.CompanyInfoError) as e:
                ci.search("가나산업", KEY, self.rg, client(body, status))
            self.assertEqual(e.exception.code, want)
            self.assertNotIn(KEY, str(logs.output))
            self.assertNotIn("가나산업", str(logs.output))


class CompanyApiTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser("u", "user")
        self.set_key(KEY)
        p = mock.patch.object(company, "_limiter", RequestLimiter(per_min=2, per_day=50))
        p.start()
        self.addCleanup(p.stop)
        self.c = TestClient(self.app)

    def set_key(self, key):
        self.app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", CORP_INFO_API_KEY=key)

    def test_off_without_key(self):
        self.set_key("")
        self.assertEqual(self.c.get("/api/company-info").json(), {"enabled": False})
        with mock.patch.object(company, "search") as s:
            r = self.c.post("/api/company-info/search", json={"name": "가나산업"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"], s.called), (503, "COMPANY_INFO_OFF", False))

    def test_search_and_limit(self):
        self.assertEqual(self.c.get("/api/company-info").json(), {"enabled": True})
        items = ci.to_companies([row()], "가나산업", RegionGraph())
        with mock.patch.object(company, "search", return_value=items):
            codes = [self.c.post("/api/company-info/search", json={"name": " 가나산업 "}) for _ in range(3)]
        self.assertEqual(codes[0].json()["items"][0]["region"], "REGION:1168000000")
        self.assertEqual([r.status_code for r in codes], [200, 200, 429])

    def test_outage_message_has_no_cause(self):
        with mock.patch.object(company, "search", side_effect=ci.CompanyInfoError("KEY")):
            r = self.c.post("/api/company-info/search", json={"name": "가나산업"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "COMPANY_INFO_UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()
