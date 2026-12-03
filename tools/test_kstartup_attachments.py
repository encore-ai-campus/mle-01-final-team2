"""K-Startup 첨부: 사람이 받은 파일을 공고에 잇고, 읽은 결과를 청크로 넣기(사이트 접속·로컬 데이터 없이)."""
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import import_kstartup_attachments as imp  # noqa: E402
from graphrag import data  # noqa: E402


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.inbox, self.store = root / "manual_inbox", root / "manual"
        (self.inbox / "179839").mkdir(parents=True)
        (self.inbox / "179839" / "공고문.hwp").write_bytes(b"\xd0\xcf\x11\xe0one")
        (self.inbox / "179839" / "포스터.png").write_bytes(b"\x89PNGx")
        (self.inbox / "178017_모집공고.pdf").write_bytes(b"%PDF-two")
        (self.inbox / "이름만.hwp").write_bytes(b"\xd0\xcf\x11\xe0three")

    def tearDown(self):
        self.tmp.cleanup()

    def test_notice_from_folder_or_prefix(self):
        self.assertEqual(imp.notice_of(self.inbox / "179839" / "공고문.hwp", self.inbox), "179839")
        self.assertEqual(imp.notice_of(self.inbox / "178017_모집공고.pdf", self.inbox), "178017")
        self.assertIsNone(imp.notice_of(self.inbox / "이름만.hwp", self.inbox))

    def test_collect_copies_new_text_files_once(self):
        r = imp.collect(self.inbox, self.store)
        self.assertEqual((r["added"], r["total"]), (2, 2))
        reasons = sorted(s["reason"] for s in r["skipped"])
        self.assertTrue(reasons[0].startswith("공고번호를 모름") and reasons[1].startswith("읽을 수 없는 형식"), reasons)
        man = json.loads((self.store / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(x["notice_id"] for x in man["results"]), ["KSTARTUP:178017", "KSTARTUP:179839"])
        for x in man["results"]:
            self.assertTrue((self.store / x["saved_as"]).exists())
            self.assertTrue(x["saved_as"].startswith(x["notice_id"].split(":")[1] + "_"))
        self.assertEqual(imp.collect(self.inbox, self.store)["added"], 0)  # 같은 파일은 다시 넣지 않는다
        self.assertTrue((self.inbox / "179839" / "공고문.hwp").exists())  # inbox는 지우지 않는다


class LoadTests(unittest.TestCase):
    ELIG = "신청 자격: 공고일 기준 서울에 본사를 둔 창업 3년 이내 기업으로 대표자가 만 39세 이하인 경우"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ext = root / "attachment_extractions" / "manual"
        self.ext.mkdir(parents=True)
        text = "1. 개요\n" + self.ELIG + "\n2. 지원 내용\n"
        s, e = text.index("신청 자격"), text.index("\n2.")
        (self.ext / "a.txt").write_text(text, encoding="utf-8")
        (self.ext / "b.txt").write_text(text, encoding="utf-8")  # 같은 공고문의 PDF 판(같은 글)
        sec = [{"label": "ELIGIBILITY", "start": s, "end": e}]
        report = {"items": [
            {"notice_id": "KSTARTUP:1", "status": "OK", "text_file": "a.txt", "sections": sec},
            {"notice_id": "KSTARTUP:1", "status": "OK", "text_file": "b.txt", "sections": sec},
            {"notice_id": "KSTARTUP:2", "status": "TEXT_EMPTY", "text_file": "c.txt", "sections": []},
        ]}
        (self.ext / "extraction_report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        row = {"announcement_id": "1", "title": "공고", "source_api_fields": {}, "eligibility_text": "", "announcement_body": ""}
        self.kst = root / "k.jsonl"
        self.kst.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_extraction_keeps_only_read_files(self):
        _, att = data.read_extraction(self.ext)
        self.assertEqual(list(att), ["KSTARTUP:1"])
        self.assertEqual(data.read_extraction(self.ext / "없음")[1], {})

    def test_same_text_in_two_files_counts_once(self):
        ed, att = data.read_extraction(self.ext)
        secs = list(data.attachment_sections(ed, att["KSTARTUP:1"]))
        self.assertEqual([(lb, o) for lb, o, _, _ in secs], [("ELIGIBILITY", "ATTACHMENT")])

    def test_kstartup_notice_gets_attachment_chunks(self):
        rg = mock.Mock()
        rg.resolve_abbr.return_value = None
        with mock.patch.object(data, "KST", self.kst), mock.patch.object(data, "KST_EXTRACTED", self.ext):
            notices, chunks = data.load_kstartup(rg, Counter())
        self.assertTrue(notices[0]["text_sources"]["attachment"])
        att = [c for c in chunks if c["section"] == "att_eligibility"]
        self.assertEqual([c["chunk_id"] for c in att], ["KSTARTUP:1#att_eligibility:0"])
        self.assertEqual(len({c["chunk_id"] for c in chunks}), len(chunks))


if __name__ == "__main__":
    unittest.main()
