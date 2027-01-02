"""중소벤처24 고른 공고(2026-12-23): 정리층 변환과 출처 연결."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from tools import collect_smes24 as C  # noqa: E402
from tools import preprocess_notices as PN  # noqa: E402

DATA = ROOT / "data" / "smes24"
SELECTIONS = sorted(DATA.glob("selection_*.csv"))  # 고른 날마다 한 파일. notices.jsonl에는 모두 들어 있다
NEW = {"280622762", "280622793"}  # 2027-01-02에 더한 소담상회 2건


class CleanSmes24Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notices, cls.chunks = PN.clean_smes24(DATA / "notices.jsonl", "2026-12-23")
        cls.by = {n["source_id"]: n for n in cls.notices}

    def test_counts_and_ids(self):
        self.assertEqual(len(self.notices), 55)
        self.assertEqual(len({n["notice_id"] for n in self.notices}), 55)
        self.assertEqual(sum(n["is_open"] for n in self.notices if n["source_id"] not in NEW), 3)
        self.assertEqual(len({c["chunk_id"] for c in self.chunks}), len(self.chunks))
        self.assertEqual({c["notice_id"] for c in self.chunks}, {n["notice_id"] for n in self.notices})

    def test_api_end_date_is_not_used_as_deadline(self):
        self.assertEqual(self.by["217181838"]["application_end"], "2025-11-07")  # API는 사업기간 끝 2026-12-31
        self.assertEqual(self.by["280602184"]["application_end"], "2026-10-30")  # API는 2099-12-31
        self.assertFalse(any((n["application_end"] or "").startswith("2099") for n in self.notices))
        for n in self.notices:
            if n["application_end"]:
                self.assertLessEqual(n["application_start"], n["application_end"], n["notice_id"])

    def test_budget_notice_closes_after_project_ends(self):
        n = self.by["238841256"]
        self.assertEqual((n["is_open"], n["application_end"], n["apply_status_kind"]), (True, None, "UNTIL_BUDGET_EXHAUSTED"))
        later, _ = PN.clean_smes24(DATA / "notices.jsonl", "2027-01-01")
        self.assertEqual({x["source_id"] for x in later if x["is_open"]}, NEW)
        last, _ = PN.clean_smes24(DATA / "notices.jsonl", "2027-01-25")  # LOTTE ON은 01-24에 끝난다
        self.assertEqual({x["source_id"] for x in last if x["is_open"]}, {"280622762"})

    def test_text_and_url_are_clean(self):
        for n in self.notices:
            self.assertTrue(n["detail_url"].startswith("https://"), n["notice_id"])
            for f in ("title", "eligibility_text", "body_text", "support_text", "apply_method_text", "contact_text"):
                self.assertIsNone(PN.ENTITY.search(n[f] or ""), (n["notice_id"], f))

    def test_region_tags_resolve(self):
        from tools.graphrag import region_filter as RF
        from tools.graphrag.regions import RegionGraph

        rg = RegionGraph()
        n = self.by["280575140"]
        self.assertEqual(RF.region_label(n, rg)[1], "대구")
        self.assertEqual(RF.region_label(self.by["280605259"], rg)[0], RF.UNKNOWN)
        for x in self.notices:
            if x["region_tags_hint"]:
                want = RF.NATIONAL if x["region_tags_hint"] == ["전국"] else RF.SIDO
                self.assertEqual(RF.region_label(x, rg)[0], want, x["notice_id"])

    def test_open_notices_use_texts_from_original_site(self):
        site = {k: v for p in DATA.glob("site_texts_*.json") for k, v in json.loads(p.read_text(encoding="utf-8")).items()}
        self.assertEqual({n["source_id"] for n in self.notices if n["is_open"]}, set(site))
        for sn in site:
            n = self.by[sn]
            self.assertIn("소상공인확인서" if sn not in NEW else "「소상공인기본법」 제2조에 따른 소상공인", n["eligibility_text"])
            ex = [c for c in self.chunks if c["notice_id"] == n["notice_id"] and c["section"].startswith("att_exclusion")]
            self.assertEqual([c["text"] for c in ex], [n["exclusion_text"]])
            self.assertEqual(ex[0]["origin"], "ATTACHMENT")
        self.assertIn("[5차 공고]", self.by["280581226"]["support_text"])
        self.assertNotIn("[1차 공고]", self.by["280581226"]["support_text"])

    def test_selection_csv_matches_file(self):
        rows = {}
        for p in SELECTIONS:
            with open(p, encoding="utf-8-sig", newline="") as f:
                rows.update({r["공고번호"]: r for r in csv.DictReader(f)})
        self.assertEqual(set(rows), set(self.by))
        for sn, r in rows.items():
            n = self.by[sn]
            self.assertEqual([x for x in r["지역"].split("·") if x], n["region_tags_hint"] or [], sn)
            self.assertEqual((r["접수 마감일"] or None, r["마감일 확인"]), (n["application_end"], n["deadline_source"]), sn)

    def test_same_shape_as_other_sources(self):
        self.assertLess(max(len(c["text"]) for c in self.chunks), PN.MAX_CHUNK)
        self.assertEqual(self.by["280601733"]["org_names"], ["중소기업기술정보진흥원"])  # 기관 칸이 비고 사이트 이름만 있다
        self.assertEqual(self.by["280581049"]["region_tags_hint"], ["대구", "경북"])
        for n in self.notices:
            self.assertTrue(n["org_names"], n["notice_id"])
            self.assertRegex(n["source_updated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+09:00$")

    def test_long_line_is_split_without_losing_text(self):
        line = "가나다 라마 " * 400
        parts = PN.split_long_line(line)
        self.assertEqual("".join(line.split()), "".join("".join(parts).split()))
        self.assertTrue(all(len(p) < PN.MAX_CHUNK for p in parts))
        self.assertTrue(all(len(p) < PN.MAX_CHUNK for p in PN.split_long_line("가" * 5000)))
        self.assertEqual(PN.split_long_line("짧은 줄 "), ["짧은 줄 "])

    def test_long_line_split_applies_to_smes24_only(self):
        line = "가나다 라마 " * 400
        cut = lambda source: [c["text"] for c in PN.chunk("X:1", source, "eligibility_api", "API", line, {})]  # noqa: E731
        self.assertGreater(len(cut("SMES24")), 1)
        for source in ("BIZINFO", "KSTARTUP"):  # 이미 검수·색인한 글이 바뀌지 않는다
            self.assertEqual(cut(source), [line.strip()])


class CollectSmes24Test(unittest.TestCase):
    def test_select_stops_when_notice_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.json").write_text(json.dumps({"result": {"data": []}}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                C.select(Path(d), DATA / "selection_20261223.csv", Path(d) / "out.jsonl", "2026-12-23")
            self.assertFalse((Path(d) / "out.jsonl").exists())

    def test_fetch_error_does_not_show_key(self):
        import urllib.error

        err = urllib.error.HTTPError("https://x/?token=SECRET", 500, "SECRET", {}, None)
        with mock.patch.dict("os.environ", {"SMES24_API_KEY": "SECRET"}), mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(SystemExit) as cm:
                C.fetch("20261201", "20261202", Path("unused"))
        self.assertNotIn("SECRET", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
