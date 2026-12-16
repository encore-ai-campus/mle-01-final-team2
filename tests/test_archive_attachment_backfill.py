"""보관 공고 첨부 청크 되살리기(tools/pipeline/archive.backfill_attachments) 시험. 임시 폴더만 쓴다.

실행: python -m unittest tests.test_archive_attachment_backfill -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.pipeline import archive as A  # noqa: E402

TEXT = "가. 신청자격\n" + "경기도 소재 중소기업으로 사업자등록 후 1년 이상 지난 기업. " * 3 + "\n나. 접수기간\n2026. 12. 1. ~ 12. 10.\n"


def _w(p: Path, rows):
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


class BackfillTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ext = self.tmp / "extracted"
        d = self.ext / "20261124_101546"
        d.mkdir(parents=True)
        (self.ext / "forms").mkdir()  # 보고서 없는 폴더는 고르지 않는다
        (d / "a.txt").write_text(TEXT, encoding="utf-8")
        e = TEXT.index("나.")
        (d / "extraction_report.json").write_text(json.dumps({"items": [
            {"notice_id": "BIZINFO:PBLN_1", "status": "OK", "file": "a.pdf", "text_file": "a.txt",
             "sections": [{"label": "ELIGIBILITY", "start": 0, "end": e}, {"label": "CONTACT", "start": e, "end": len(TEXT)}]},
            {"notice_id": "BIZINFO:PBLN_2", "status": "OK", "file": "a.pdf", "text_file": "a.txt",
             "sections": [{"label": "ELIGIBILITY", "start": 0, "end": e}]},
            {"notice_id": "BIZINFO:PBLN_3", "status": "FAILED", "file": "b.pdf", "text_file": None, "sections": []},
        ]}, ensure_ascii=False), encoding="utf-8")
        self.arch = self.tmp / "closed"
        self.arch.mkdir()
        _w(self.arch / "notices.jsonl", [
            {"notice_id": f"BIZINFO:PBLN_{i}", "source_system": "BIZINFO", "region_concept_ids": ["REGION:41"], "attachments": {"count": 1, "text_extracted": 0}}
            for i in (1, 2, 3)])
        _w(self.arch / "chunks.jsonl", [
            {"chunk_id": "BIZINFO:PBLN_1#title_summary:0", "notice_id": "BIZINFO:PBLN_1", "origin": "API", "text": "t", "is_open": False},
            {"chunk_id": "BIZINFO:PBLN_2#att_eligibility@f0-0:0", "notice_id": "BIZINFO:PBLN_2", "origin": "ATTACHMENT", "text": "t", "is_open": False}])

    def test_dry_run_counts_without_writing(self):
        before = (self.arch / "chunks.jsonl").read_text(encoding="utf-8")
        r = A.backfill_attachments(self.ext, self.arch, apply=False, today="2026-12-16")
        self.assertEqual(r["ids"], ["BIZINFO:PBLN_1"])  # 2는 이미 첨부 청크가 있고, 3은 추출 실패
        self.assertFalse(r["applied"])
        self.assertEqual((self.arch / "chunks.jsonl").read_text(encoding="utf-8"), before)

    def test_apply_adds_eligibility_only_and_is_idempotent(self):
        r = A.backfill_attachments(self.ext, self.arch, apply=True, today="2026-12-16")
        self.assertTrue(r["applied"])
        chunks = A._jsonl(self.arch / "chunks.jsonl")
        new = [c for c in chunks if c["notice_id"] == "BIZINFO:PBLN_1" and c["origin"] == "ATTACHMENT"]
        self.assertEqual(len(new), r["chunks_added"])
        self.assertTrue(new and all(c["section"].startswith("att_eligibility@f0-") for c in new))  # CONTACT 구간은 넣지 않는다
        self.assertTrue(all(c["is_open"] is False and c["region_concept_ids"] == ["REGION:41"] for c in new))
        n1 = {n["notice_id"]: n for n in A._jsonl(self.arch / "notices.jsonl")}["BIZINFO:PBLN_1"]
        self.assertEqual(n1["attachments"]["text_extracted"], 1)
        self.assertEqual(n1["attachment_chunks_backfilled_at"], "2026-12-16")
        again = A.backfill_attachments(self.ext, self.arch, apply=True, today="2026-12-17")
        self.assertEqual(again["chunks_added"], 0)
        self.assertEqual(len(A._jsonl(self.arch / "chunks.jsonl")), len(chunks))


if __name__ == "__main__":
    unittest.main()
