"""기업마당 첨부 내려받기: 여러 첨부 URL이 '@'로 이어질 때 파일마다 제 토큰을 쓰는지, 양식 목록 필터(네트워크 없이)."""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import download_bizinfo_attachments as dl  # noqa: E402

BASE = "https://www.bizinfo.go.kr/cmm/fms/getImageFile.do?atchFileId=FILE_1"


class FakeResp(io.BytesIO):
    headers = {"Content-Type": "application/x-hwp", "Content-Length": None}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TokenTests(unittest.TestCase):
    def test_each_file_uses_its_own_token(self):
        item = {"flpthNm": f"{BASE}&fileSn=0&downloadToken=AAA@{BASE}&fileSn=1&downloadToken=BBB@{BASE}&fileSn=2&downloadToken=CCC"}
        for sn, tok in (("0", "AAA"), ("1", "BBB"), ("2", "CCC")):
            a = {"notice_id": "BIZINFO:PBLN_1", "role": "ATTACHMENT", "file_name": "신청서.hwp", "file_sn": sn,
                 "atch_file_id": "FILE_1", "file_extension": "hwp"}
            with mock.patch.object(dl.urllib.request, "urlopen", return_value=FakeResp(b"\xd0\xcf\x11\xe0body")) as op:
                rec, body = dl.download_one(item, a, 10_000)
            url = op.call_args[0][0].full_url
            self.assertTrue(url.endswith(f"fileSn={sn}&downloadToken={tok}"), url)
            self.assertEqual(rec["status"], "OK")
            self.assertNotIn(tok, json.dumps(rec))  # 토큰은 기록에 남기지 않는다


class FormTargetTests(unittest.TestCase):
    def test_only_readable_draft_forms(self):
        rows = [
            {"attachment_id": "A", "labels": ["APPLICATION"], "readable": True, "is_example": False},
            {"attachment_id": "B", "labels": ["BUSINESS_PLAN", "CONSENT"], "readable": True, "is_example": False},
            {"attachment_id": "C", "labels": ["CONSENT"], "readable": True, "is_example": False},
            {"attachment_id": "D", "labels": ["APPLICATION"], "readable": False, "is_example": False},
            {"attachment_id": "E", "labels": ["APPLICATION"], "readable": True, "is_example": True},
        ]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            self.assertEqual(dl.form_targets(p), {"A", "B"})


if __name__ == "__main__":
    unittest.main()
