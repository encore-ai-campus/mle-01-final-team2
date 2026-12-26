"""preprocess_notices 단위 시험. 실행: python tools/test_preprocess.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from preprocess_notices import carry_closed, chunk, clean_text, iso_date, norm_for_fidelity, norm_title_key, signals, split_org  # noqa: E402


class CleanTests(unittest.TestCase):
    def test_crlf_entities_nbsp_zero_width(self):
        self.assertEqual(clean_text("기술개발(R&amp;D)\r\n○ 지원 내용​  \r\n\r\n\r\n끝"), "기술개발(R&D)\n○ 지원 내용\n\n끝")

    def test_none_and_empty(self):
        self.assertIsNone(clean_text(None))
        self.assertIsNone(clean_text("  \n "))

    def test_does_not_change_content(self):
        s = "창업 7년 이내 기업(공고일 기준)\n※ 예비창업자 가능"
        self.assertEqual(clean_text(s), s)

    def test_fidelity_ignores_only_whitespace_and_entities(self):
        self.assertEqual(norm_for_fidelity("A&amp;B\r\n C"), norm_for_fidelity("A&B C"))
        self.assertNotEqual(norm_for_fidelity("7년 이내"), norm_for_fidelity("5년 이내"))

    def test_iso_date(self):
        self.assertEqual(iso_date("20261118"), "2026-11-18")
        self.assertEqual(iso_date("2026-11-18"), "2026-11-18")
        self.assertIsNone(iso_date("2026/11/18"))
        self.assertIsNone(iso_date(None))


class OrgTests(unittest.TestCase):
    def test_titles_are_left_to_org_title_step(self):
        """직함은 split_org가 떼지 않는다(ORG-1 단계 몫). 예전 규칙은 마지막 낱말 전체를 직함으로 봐 '재단법인'을 기관으로 만들었다."""
        o = split_org("재단법인 서울창조경제혁신센터장")
        self.assertEqual(o["org_names"], ["재단법인 서울창조경제혁신센터장"])
        self.assertEqual(o["org_role_titles"], [None])
        self.assertEqual(o["org_raw"], "재단법인 서울창조경제혁신센터장")

    def test_multiple_orgs(self):
        o = split_org("파주시, (재)경기테크노파크")
        self.assertEqual(o["org_names"], ["파주시", "(재)경기테크노파크"])
        self.assertIn("multiple_orgs", o["org_flags"])

    def test_multiple_orgs_with_slash(self):
        o = split_org("중소벤처기업부 장관/중소벤처기업진흥공단 이사장")
        self.assertEqual(o["org_names"], ["중소벤처기업부 장관", "중소벤처기업진흥공단 이사장"])  # 직함은 다음 단계(ORG-1 org_names)에서 뗀다
        self.assertEqual(o["org_role_titles"], [None, None])
        self.assertIn("multiple_orgs", o["org_flags"])
        self.assertEqual(split_org("한국토지주택공사/한국표준협회")["org_names"], ["한국토지주택공사", "한국표준협회"])

    def test_single_token_org_not_split(self):
        self.assertEqual(split_org("서울경제진흥원")["org_names"], ["서울경제진흥원"])


class GroupTests(unittest.TestCase):
    def test_title_key_ignores_year_round_and_extension(self):
        self.assertEqual(norm_title_key("2026년 3차 입주기업 모집 (연장)"), norm_title_key("2025년 1차 입주기업 모집"))

    def test_signals(self):
        self.assertEqual(signals("입주기업 모집 (연장)"), ["연장"])


class ChunkTests(unittest.TestCase):
    def test_short_and_redaction_only_dropped_ids_unique(self):
        self.assertEqual(chunk("N", "S", "x", "API", "창업교육", {}), [])
        self.assertEqual(chunk("N", "S", "x", "API", "[REDACTED_CONTACT]" * 3, {}), [])
        long = "\n".join(["창업 7년 이내 기업을 대상으로 사업화 자금을 지원합니다."] * 60)
        cs = chunk("N", "S", "x", "API", long, {})
        self.assertGreater(len(cs), 1)
        self.assertEqual(len({c["chunk_id"] for c in cs}), len(cs))
        self.assertTrue(all(len(c["text"]) <= 920 for c in cs))


class CarryClosedTests(unittest.TestCase):
    def test_missing_bizinfo_notices_are_kept_as_closed_with_chunks(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            prev = Path(d)
            rows = [{"notice_id": "B:1", "source_system": "BIZINFO", "is_open": True, "period_status": "OPEN_NO_DATE_DEADLINE", "title": "가\u2028나"},
                    {"notice_id": "B:2", "source_system": "BIZINFO", "is_open": True, "period_status": "OPEN_WITH_DEADLINE"},
                    {"notice_id": "K:1", "source_system": "KSTARTUP", "is_open": False}]
            (prev / "notices.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
            chunks = [{"chunk_id": "B:1#t:0", "notice_id": "B:1", "is_open": True}, {"chunk_id": "B:2#t:0", "notice_id": "B:2", "is_open": True}]
            (prev / "chunks.jsonl").write_text("\n".join(json.dumps(c) for c in chunks) + "\n", encoding="utf-8")
            carried, cchunks, info = carry_closed(prev, [{"notice_id": "B:2"}], [])
        self.assertEqual([r["notice_id"] for r in carried], ["B:1", "K:1"])  # 이번에 있는 B:2는 잇지 않는다
        self.assertEqual(carried[1]["closed_reason"], "OUT_OF_COLLECTION_WINDOW")  # K-Startup 수집 범위 밖(2026-12-01)
        self.assertEqual((carried[0]["is_open"], carried[0]["period_status"], carried[0]["closed_reason"]), (False, "CLOSED", "NOT_IN_CURRENT_API"))
        self.assertEqual(carried[0]["title"], "가\u2028나")  # 줄 구분 문자가 든 본문도 한 줄로 읽는다
        self.assertEqual([(c["chunk_id"], c["is_open"]) for c in cchunks], [("B:1#t:0", False)])
        self.assertEqual(info, {"from": prev.name, "notices": 2, "chunks": 1})

    def test_validate_accepts_kstartup_notice_gone_from_raw(self):
        import json
        import tempfile
        from collections import Counter

        from preprocess_notices import validate

        raw = Path(tempfile.mkdtemp())
        (raw / "announcements_all.jsonl").write_text(json.dumps({"pbanc_sn": "1"}) + "\n", encoding="utf-8")
        ns = [{"notice_id": f"KSTARTUP:{i}", "source_system": "KSTARTUP", "source_id": i, "is_open": False, "title": "공고",
               "application_start": None, "application_end": None, "detail_url": None, "guide_url": None} for i in ("1", "2")]
        cs = [{"chunk_id": f"c{i}", "notice_id": f"KSTARTUP:{i}", "source_system": "KSTARTUP", "section": "body", "text": "본문 " * 20} for i in ("1", "2")]
        v = validate(ns, cs, raw, Counter())
        self.assertEqual((v["notice_count"], v["kstartup_not_in_raw"], v["kstartup_fidelity_mismatch"]), (2, 1, 0))

    def test_no_previous_snapshot(self):
        self.assertEqual(carry_closed(None, [], [])[2], {"from": None, "notices": 0})


if __name__ == "__main__":
    unittest.main()
