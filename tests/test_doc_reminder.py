"""필수 서류 반년 갱신 알림(tools/doc_reminder.py). 네트워크 없이 돈다."""
import io
import re
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from tools import doc_reminder as D

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 29)


class DocReminderTest(unittest.TestCase):
    def test_labels_match_the_web(self):
        src = (ROOT / "web/lib/documents.ts").read_text(encoding="utf-8")
        web = dict(re.findall(r'\{ id: "([a-z_]+)", label: "([^"]+)"', src))
        self.assertEqual(D.LABEL, {k: v for k, v in web.items() if k not in ("id_card", "biz_plan")})
        self.assertIn(f"RENEW_DAYS = {D.RENEW_DAYS};", src)

    def test_latest_upload_of_each_kind_counts(self):
        old, new = "2026-01-05T01:00:00Z", "2026-12-01T01:00:00+00:00"
        files = [{"name": "1.national_tax-a", "created_at": old}, {"name": "2.national_tax-b", "created_at": new},  # 새로 올렸다
                 {"name": "3.biz_reg-c", "created_at": old}, {"name": "4.id_card-d", "created_at": old},
                 {"name": "5.biz_plan-e", "created_at": old}, {"name": "6-종류없음", "created_at": old}, {"name": "7.vat-f", "created_at": "x"}]
        got = D.due(files, TODAY)
        self.assertEqual([(d["notice_id"], d["title"], d["days"]) for d in got], [("DOC:biz_reg:20260105:1", "사업자등록증", 358)])
        self.assertEqual(D.due(files[2:3], date(2027, 1, 4))[0]["notice_id"], "DOC:biz_reg:20260105:2")  # 1년째에 다시 한 번

    def test_label_of(self):
        self.assertEqual(D.label_of("DOC:vat:20260105:1"), "부가세 과세표준증명")
        self.assertIsNone(D.label_of("BIZINFO:PBLN_1"))

    def test_one_failed_list_does_not_stop_others(self):
        ok = mock.Mock(status_code=200, json=lambda: [{"id": "1", "name": "1.vat-a", "created_at": "2026-01-01T00:00:00Z"}, {"id": None, "name": "폴더"}])
        http = mock.Mock()
        http.post.side_effect = [mock.Mock(status_code=500), ok]
        out = io.StringIO()
        with redirect_stdout(out):
            got = D.fetch(http, "https://x.test", "k", ["user-a", "user-b"])
        self.assertEqual({k: len(v) for k, v in got.items()}, {"user-b": 1})
        self.assertNotIn("user-a", out.getvalue())


if __name__ == "__main__":
    unittest.main()
