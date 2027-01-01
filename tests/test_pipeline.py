"""일일 데이터 파이프라인 시험: 마감 공고 분리·보관소 읽기·검증 규칙. 네트워크·실데이터 없이 임시 폴더만 쓴다.

실행: python -m unittest tests.test_pipeline -v
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import collect_kstartup_full as K
from tools.graphrag import cleaned
from tools.pipeline import archive as A
from tools.pipeline import closed_check as C
from tools.pipeline import daily as D


def notice(nid, is_open=True, end=None, kind="DATE_RANGE", source="KSTARTUP", **kw):
    return {"notice_id": nid, "source_system": source, "is_open": is_open, "application_end": end, "apply_status_kind": kind,
            "title": nid, **kw}


def chunk(nid, i=0):
    return {"chunk_id": f"{nid}#{i}", "notice_id": nid, "source_system": "KSTARTUP", "text": "본문 " * 10, "is_open": True}


def write(d: Path, notices, chunks):
    d.mkdir(parents=True, exist_ok=True)
    (d / "notices.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in notices), encoding="utf-8")
    (d / "chunks.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in chunks), encoding="utf-8")


def read(p: Path):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.snap, self.arch = self.tmp / "cleaned" / "20261201", self.tmp / "archive"

    def test_moves_closed_and_deadline_passed_keeps_open(self):
        write(self.snap, [notice("K:1"), notice("K:2", is_open=False), notice("K:3", end="2026-11-30"),
                          notice("B:4", is_open=False, source="BIZINFO", end=None, kind="UNPARSED"), notice("K:5", end=None, kind="UNPARSED")],
              [chunk("K:1"), chunk("K:2"), chunk("K:3"), chunk("B:4"), chunk("K:5")])
        s = A.split(self.snap, "2026-12-01", self.arch)
        self.assertEqual({r["notice_id"] for r in read(self.snap / "notices.jsonl")}, {"K:1", "K:5"})
        self.assertEqual({c["notice_id"] for c in read(self.snap / "chunks.jsonl")}, {"K:1", "K:5"})
        arch = {r["notice_id"]: r for r in read(self.arch / "notices.jsonl")}
        self.assertEqual(set(arch), {"K:2", "K:3", "B:4"})
        self.assertEqual(arch["K:3"]["closed_reason"], "DEADLINE_PASSED")
        self.assertEqual(arch["B:4"]["closed_reason"], "NOT_IN_CURRENT_API")
        self.assertTrue(all(r["is_open"] is False and r["period_status"] == "CLOSED" and r["archived_at"] == "2026-12-01" for r in arch.values()))
        self.assertEqual((s["open"], s["newly_archived"], s["archive_total"]), (2, 3, 3))
        self.assertTrue(all(c["is_open"] is False for c in read(self.arch / "chunks.jsonl")))

    def test_idempotent_keeps_first_archived_at_and_reopens(self):
        write(self.snap, [notice("K:1"), notice("K:2", is_open=False)], [chunk("K:1"), chunk("K:2")])
        A.split(self.snap, "2026-12-01", self.arch)
        s2 = A.split(self.snap, "2026-12-01", self.arch)  # 같은 입력을 다시: 결과가 같다
        self.assertEqual((s2["newly_archived"], s2["archive_total"]), (0, 1))
        nxt = self.tmp / "cleaned" / "20261205"
        write(nxt, [notice("K:2"), notice("K:6", is_open=False)], [chunk("K:2"), chunk("K:6")])  # K:2가 다시 열림
        s3 = A.split(nxt, "2026-12-05", self.arch)
        arch = {r["notice_id"]: r for r in read(self.arch / "notices.jsonl")}
        self.assertEqual(set(arch), {"K:6"})
        self.assertEqual(s3["reopened"], 1)
        self.assertEqual({c["notice_id"] for c in read(self.arch / "chunks.jsonl")}, {"K:6"})

    def test_update_keeps_first_archived_date(self):
        write(self.snap, [notice("K:2", is_open=False, title="옛 제목")], [chunk("K:2")])
        A.split(self.snap, "2026-12-01", self.arch)
        nxt = self.tmp / "cleaned" / "20261203"
        write(nxt, [notice("K:2", is_open=False, title="새 제목")], [chunk("K:2", 1)])
        A.split(nxt, "2026-12-03", self.arch)
        r = read(self.arch / "notices.jsonl")[0]
        self.assertEqual((r["title"], r["archived_at"]), ("새 제목", "2026-12-01"))
        self.assertEqual([c["chunk_id"] for c in read(self.arch / "chunks.jsonl")], ["K:2#1"])


class BackfillTests(unittest.TestCase):
    def test_backfill_adds_only_missing_and_is_idempotent(self):
        tmp = Path(tempfile.mkdtemp())
        old, cur, arch = tmp / "20261129", tmp / "20261130", tmp / "arch"
        write(old, [notice("K:1", is_open=False), notice("K:2"), notice("K:3", is_open=False)], [chunk("K:1"), chunk("K:3")])
        write(cur, [notice("K:2")], [chunk("K:2")])
        write(arch, [notice("K:3", is_open=False)], [])
        s = A.backfill(old, cur, "2026-12-01", arch)
        self.assertEqual((s["added"], s["ids"], s["archive_total"]), (1, ["K:1"], 2))
        r = {x["notice_id"]: x for x in read(arch / "notices.jsonl")}["K:1"]
        self.assertEqual((r["is_open"], r["closed_reason"], r["backfilled_from"]), (False, "OUT_OF_COLLECTION_WINDOW", "20261129"))
        self.assertEqual([c["notice_id"] for c in read(arch / "chunks.jsonl")], ["K:1"])
        self.assertEqual(A.backfill(old, cur, "2026-12-01", arch)["added"], 0)  # 다시 돌려도 같다
        self.assertEqual({x["notice_id"] for x in read(cur / "notices.jsonl")}, {"K:2"})  # 지금 스냅숏은 그대로


class ArchiveReadTests(unittest.TestCase):
    def test_raw_rows_adds_archived_not_in_snapshot(self):
        tmp = Path(tempfile.mkdtemp())
        snap, arch = tmp / "20261201", tmp / "arch"
        write(snap, [notice("K:1")], [chunk("K:1")])
        write(arch, [notice("K:1", is_open=False), notice("K:9", is_open=True)], [])
        rows = {r["notice_id"]: r for r in cleaned.raw_rows(snap, arch)}
        self.assertTrue(rows["K:1"]["is_open"])  # 스냅숏이 이긴다
        self.assertFalse(rows["K:9"]["is_open"])  # 보관 공고는 언제나 마감

    def test_archived_chunk_window(self):
        rows = [{"notice_id": "a", "archived_at": "2026-11-01"}, {"notice_id": "b", "archived_at": "2026-06-01"}, {"notice_id": "c"}]
        self.assertEqual(cleaned._archived_chunk_ids(rows, "20261201", 90), {"a", "c"})


class ValidateTests(unittest.TestCase):
    def rep(self, **v):
        return {"validation": {"notice_count": 10, "open_by_source": {"BIZINFO": 100, "KSTARTUP": 50}, **v}}

    def test_passes_normal(self):
        self.assertEqual(D.check_cleaned(self.rep(), self.rep()), [])

    def test_blocks_duplicates_orphans_and_big_drop(self):
        bad = D.check_cleaned(self.rep(notice_id_duplicates=2, chunks_without_notice=1, open_by_source={"BIZINFO": 30, "KSTARTUP": 50}), self.rep())
        self.assertEqual(len(bad), 3)
        self.assertIn("BIZINFO", bad[-1])

    def test_notices_that_reached_their_deadline_are_not_a_drop(self):
        p = Path(tempfile.mkdtemp()) / "notices.jsonl"
        rows = [("KSTARTUP", True, "2026-12-31")] * 52 + [("KSTARTUP", True, "2027-01-05")] * 40 + [("KSTARTUP", True, None)] * 4 + [("KSTARTUP", False, None)]
        p.write_text("".join(json.dumps({"source_system": s, "is_open": o, "application_end": e}) + "\n" for s, o, e in rows), encoding="utf-8")
        prev = self.rep(open_by_source={"KSTARTUP": 96})
        self.assertEqual(D.still_open(p, "2027-01-01"), {"KSTARTUP": 44})
        now = lambda n: D.check_cleaned(self.rep(open_by_source={"KSTARTUP": n}), prev, D.still_open(p, "2027-01-01"))  # noqa: E731
        self.assertEqual(now(44), [])
        self.assertEqual(len(now(21)), 1)  # 마감과 상관없이 줄어든 것은 그대로 멈춘다
        self.assertEqual(len(D.check_cleaned(self.rep(open_by_source={"KSTARTUP": 44}), prev, D.still_open(p.with_name("x"), "2027-01-01"))), 1)

    def test_small_sources_and_first_run_are_not_blocked(self):
        prev = self.rep(open_by_source={"BIZINFO": 100, "KSTARTUP": 10})
        self.assertEqual(D.check_cleaned(self.rep(open_by_source={"BIZINFO": 90, "KSTARTUP": 1}), prev), [])
        self.assertEqual(D.check_cleaned(self.rep(), None), [])


class MassCloseTests(unittest.TestCase):
    """기업마당이 마감일 없는 공고를 한꺼번에 마감한 날(2027-01-01)."""
    FULL = {"complete": True, "totCnt_reported": 30, "unique_pblancId": 30}

    @staticmethod
    def page(url, mark=True):
        i = url.split("=")[-1]
        reason = '<span class="s_title">조기마감 사유</span>\r\n\t<div class="txt">조기종료 자동처리</div>' if mark else ""
        return f"<html>{i} {reason}<span>사업개요</span></html>"

    @staticmethod
    def gone(n=50):
        return [notice(f"BIZINFO:P{i}", source="BIZINFO", kind="BUDGET", detail_url=f"https://www.bizinfo.go.kr/v.do?pblancId=P{i}") for i in range(n)]

    def confirm(self, get, manifest=None, n=50):
        return C.confirm(self.gone(n), manifest or self.FULL, "20270102", get=get, wait=0)

    def test_closed_when_every_page_read_says_so(self):
        r = self.confirm(self.page)
        self.assertEqual((r["closed"], r["read"], r["marked"], r["retry"]), (50, C.SAMPLE, C.SAMPLE, False))
        self.assertEqual(self.confirm(self.page, n=12)["closed"], 12)

    def test_one_page_without_the_mark_is_enough_to_refuse(self):
        seen = []
        r = self.confirm(lambda u: self.page(u, mark=seen.append(u) or len(seen) != 7))
        self.assertEqual((r["closed"], r["retry"], r["read"]), (0, False, 7))

    def test_empty_reason_is_not_a_mark(self):
        html = 'P1 사업개요 <span class="s_title">조기마감 사유</span><div class="txt"> </div>'
        self.assertIs(C.closed_on_page(html, "BIZINFO:P1"), False)
        self.assertIsNone(C.closed_on_page("점검 중입니다 조기마감 사유", "BIZINFO:P1"))

    def test_site_down_means_try_again_later(self):
        calls = []

        def down(url):
            calls.append(url)
            raise TimeoutError

        r = self.confirm(down)
        self.assertEqual((r["closed"], r["retry"]), (0, True))
        self.assertLess(len(calls), 2 * C.SAMPLE)  # 모자란 것이 분명해지면 그만 연다

    def test_a_few_unread_pages_are_tolerated(self):
        flaky = {n["notice_id"].split(":")[1] for n in self.gone()[:12]}
        r = self.confirm(lambda u: "점검" if u.split("=")[-1] in flaky else self.page(u))
        self.assertTrue(r["closed"] == 50 and C.MIN_READ <= r["read"] < C.SAMPLE)

    def test_incomplete_collection_is_never_confirmed(self):
        for m in ({**self.FULL, "complete": False}, {**self.FULL, "unique_pblancId": 29}, {}):
            r = self.confirm(lambda u: self.fail("화면을 열지 않는다"), manifest=m or {"complete": None})
            self.assertEqual((r["closed"], r["retry"]), (0, False))

    def test_other_sites_are_not_opened(self):
        rows = [{**n, "detail_url": "https://example.com/?pblancId=P1"} for n in self.gone()]
        self.assertEqual(C.confirm(rows, self.FULL, "x", get=lambda u: self.fail(u), wait=0)["closed"], 0)

    def test_vanished_counts_only_open_bizinfo_without_a_deadline(self):
        d = Path(tempfile.mkdtemp())
        biz = lambda i, **k: notice(f"BIZINFO:{i}", source="BIZINFO", **k)  # noqa: E731
        write(d / "a", [biz("gone"), biz("kept"), biz("dated", end="2027-03-01"), biz("old", is_open=False), notice("KSTARTUP:1")], [])
        write(d / "b", [biz("kept"), biz("gone", is_open=False)], [])
        self.assertEqual([n["notice_id"] for n in C.vanished(d / "a/notices.jsonl", d / "b/notices.jsonl")], ["BIZINFO:gone"])

    def test_dated_notices_that_vanish_still_stop_the_run(self):
        rep = lambda n: {"validation": {"notice_count": 10, "open_by_source": {"BIZINFO": n}}}  # noqa: E731
        self.assertEqual(D.check_cleaned(rep(237), rep(992), {"BIZINFO": 992 - 756}), [])
        self.assertEqual(len(D.check_cleaned(rep(100), rep(992), {"BIZINFO": 992 - 756})), 1)


class HousekeepingTests(unittest.TestCase):
    def test_cleanup_keeps_recent_pinned_and_latest(self):
        root = Path(tempfile.mkdtemp())
        k = root / "kstartup/raw"
        for n in ("20261120_full", "20261121_full", "20261122_full", "20261123_full", "20261124", "00_manual_x"):
            (k / n).mkdir(parents=True)
        c = root / "cleaned"
        for n in ("20261120", "20261121", "20261122"):
            (c / n).mkdir(parents=True)
        (c / "LATEST").write_text("20261120", encoding="utf-8")
        out = D.cleanup(keep={"20261121"}, retain={"kstartup/raw": 2, "cleaned": 1}, root=root)
        self.assertEqual(sorted(p.name for p in k.iterdir()), ["00_manual_x", "20261123_full", "20261124"])
        self.assertEqual(sorted(p.name for p in c.iterdir() if p.is_dir()), ["20261120", "20261121", "20261122"])  # LATEST·keep 보호
        self.assertEqual(out, {"kstartup/raw": 3, "cleaned": 0})

    def test_attachment_dir_picks_most_print_body(self):
        root = Path(tempfile.mkdtemp())
        def mk(name, role, ok):
            (root / name).mkdir()
            (root / name / "manifest.json").write_text(json.dumps({"role": role, "all": False, "results": [{"status": "OK"}] * ok}), encoding="utf-8")
        mk("20261124_094715", "PRINT_BODY", 30)
        mk("20261124_101546", "PRINT_BODY", 1381)
        mk("20261124_110333", "ATTACHMENT", 3000)
        mk("manual_20261125", "PRINT_BODY", 5000)
        self.assertEqual(D.attachment_dir(root).name, "20261124_101546")

    def test_extraction_dir_skips_forms_cache_without_report(self):
        """운영 서버(2026-12-16): 양식 캐시 extracted/forms가 이름순 마지막이라 최신 추출 폴더로 뽑혀 첨부 청크가 0이 됐다."""
        from tools.preprocess_notices import extraction_dirs

        root = Path(tempfile.mkdtemp())
        for n in ("00_manual_20261125", "20261124_094715", "20261124_101546"):
            (root / n).mkdir()
            (root / n / "extraction_report.json").write_text('{"items": []}', encoding="utf-8")
        (root / "forms" / "PBLN_1").mkdir(parents=True)               # 보고서 없는 양식 캐시
        edir, supp = extraction_dirs(root)
        self.assertEqual(edir.name, "20261124_101546")
        self.assertEqual([d.name for d in supp], ["00_manual_20261125"])
        self.assertEqual(extraction_dirs(Path(tempfile.mkdtemp())), (None, []))


class AuraSyncArgsTests(unittest.TestCase):
    def test_prunes_organizations_with_daily_limit(self):
        from tools.sync_graph_neo4j import KEY

        args = D.aura_sync_args("example.databases.neo4j.io", "20261204_053000", Path("plan.json"))
        i = args.index("--prune-labels")
        labels = args[i + 1:args.index("--max-delete")]
        self.assertEqual(labels, ["Requirement", "Condition", "Organization", "Notice"])  # 옛 기관 노드·보관소에도 없는 고아 공고도 지운다
        self.assertTrue(set(labels) <= set(KEY))  # 동기화 도구가 받는 레이블만
        self.assertIn("--prune", args)
        self.assertEqual(args[args.index("--max-delete") + 1], str(D.DAILY_MAX_DELETE))
        self.assertEqual(args[args.index("--confirm-host") + 1], "example.databases.neo4j.io")
        self.assertEqual(args[args.index("--run-id") + 1], "20261204_053000")


class CollectorTests(unittest.TestCase):
    def test_kstartup_since_rolls_365_days(self):
        self.assertEqual(K.default_since(datetime(2026, 12, 1, tzinfo=K.KST)), "2025-12-01")

    def test_kstartup_key_from_env(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"KSTARTUP_API_KEY": "abc"}):
            self.assertEqual(K.load_key(), "abc")



class KordocTests(unittest.TestCase):
    """kordoc JSON 요약과 내장 추출 결과와의 선택(노드·kordoc 없이)."""

    def setUp(self):
        from tools import extract_attachment_text as X
        from tools import kordoc_extract as KD
        self.X, self.KD = X, KD

    def test_pdf_pages_get_markers_and_offsets(self):
        d = {"fileType": "pdf", "pageCount": 2, "pages": [{"pageNumber": 1, "markdown": "가나다"}, {"pageNumber": 2, "markdown": "| 신청 자격 | 중소기업 |"}],
             "qualitySummary": {"ocrCandidatePages": []}, "warnings": []}
        r = self.KD.summarize(d, ocr=True)
        self.assertTrue(r["text"].startswith("=== p.1 ===\n가나다"))
        self.assertEqual(r["text"][r["page_offsets"][1]:].split("\n")[0], "=== p.2 ===")
        self.assertFalse(r["ocr_used"])

    def test_ocr_detected_for_images_and_scanned_pdf(self):
        img = self.KD.summarize({"fileType": "image", "markdown": "공고", "warnings": [{"code": "OCR_LOW_CONF"}]}, ocr=True)
        self.assertTrue(img["ocr_used"])
        self.assertEqual(img["warnings"], ["OCR_LOW_CONF"])
        scan = self.KD.summarize({"fileType": "pdf", "pages": [{"pageNumber": 1, "markdown": "본문"}], "warnings": [{"code": "OCR_APPLIED"}]}, ocr=True)
        self.assertTrue(scan["ocr_used"])
        self.assertFalse(self.KD.summarize({"fileType": "image", "markdown": "x"}, ocr=False)["ocr_used"])

    def rec(self, status="OK", fmt="hwp"):
        return {"file": "a." + fmt, "format": fmt, "status": status, "pages": None, "chars": 0, "warnings": [], "sections": []}

    def test_kordoc_text_replaces_builtin_and_finds_sections(self):
        kd = {"text": "1. 신청자격\n| 구분 | 내용 |\n| 대상 | 중소기업 |", "page_offsets": None, "pages": 1, "ocr_used": False, "ocr_pages": 0, "warnings": []}
        rec, text = self.X.apply_kordoc(self.rec(), "신청자격 중소기업", kd)
        self.assertEqual(rec["engine"], "kordoc")
        self.assertIn("| 대상 | 중소기업 |", text)
        self.assertIn("ELIGIBILITY", [s["label"] for s in rec["sections"]])

    def test_falls_back_when_kordoc_reads_much_less(self):
        kd = {"text": "가", "page_offsets": None, "pages": 1, "ocr_used": False, "ocr_pages": 0, "warnings": []}
        rec, text = self.X.apply_kordoc(self.rec(), "가나다라마바사아자차" * 5, kd)
        self.assertEqual((rec["engine"], text[:2]), ("builtin", "가나"))
        self.assertIn("KORDOC_FALLBACK", rec["warnings"])

    def test_ocr_result_is_low_trust(self):
        kd = {"text": "지원 대상 소상공인 " * 5, "page_offsets": None, "pages": 1, "ocr_used": True, "ocr_pages": 1, "warnings": ["OCR_LOW_CONF"]}
        rec, _ = self.X.apply_kordoc(self.rec("IMAGE_NEEDS_OCR", "png"), "", kd)
        self.assertEqual(rec["status"], "OK_OCR")
        self.assertIn("OCR_LOW_TRUST", rec["warnings"])
        self.assertIn("OCR_LOW_CONFIDENCE", rec["warnings"])
        self.assertEqual(rec["ocr"]["engine"], "kordoc-ppocrv5")

    def test_copy_protected_docs_are_not_sent(self):
        self.assertIn("DISTRIBUTION_DOC_UNSUPPORTED", self.X.KORDOC_SKIP)
        self.assertIn("ENCRYPTED", self.X.KORDOC_SKIP)


class FakeEmbedder:
    class cfg:  # noqa: N801
        model, dim = "fake", 3

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += len(texts)
        return [[float(len(t)), 1.0, 0.0] for t in texts]


class DenseIndexTests(unittest.TestCase):
    def test_rebuild_reuses_same_chunks_and_swaps_files(self):
        from agent.rag import dense
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "idx"
            e = FakeEmbedder()
            chunks = [{"chunk_id": "A#0", "text": "가나"}, {"chunk_id": "B#0", "text": "다라마"}]
            dense.build(chunks, e, path, log=lambda _: None)
            self.assertEqual(e.calls, 2)
            meta = dense.build(chunks + [{"chunk_id": "C#0", "text": "새 청크"}], e, path, log=lambda _: None)
            self.assertEqual((e.calls, meta["embedded_now"], meta["chunks"]), (3, 1, 3))
            self.assertFalse((Path(t) / "idx.tmp").exists())
            self.assertEqual(len(dense.DenseIndex.load(path)), 3)

    def test_mismatched_files_are_not_loaded(self):
        from agent.rag import dense
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)
            dense.build([{"chunk_id": "A#0", "text": "가"}], FakeEmbedder(), path, log=lambda _: None)
            (path / "ids.json").write_text(json.dumps(["A#0", "B#0"]), encoding="utf-8")
            self.assertIsNone(dense.DenseIndex.load(path))


class DenseStepTests(unittest.TestCase):
    def test_skips_without_embedding_config(self):
        from unittest import mock

        import agent.rag.embedder as E
        with tempfile.TemporaryDirectory() as t:
            run = D.Run(Path(t))
            with mock.patch.object(E, "config_from_env", return_value=None):
                D.dense_index(run, type("A", (), {"no_embed": False})())
            D.dense_index(run, type("A", (), {"no_embed": True})())
            run.log.close()
            self.assertEqual([(s["step"], s["status"]) for s in run.steps], [("dense_index", "skip"), ("dense_index", "skip")])


class DenseBatchTests(unittest.TestCase):
    """2026-12-16: CPU 임베딩 서버 시간 초과(청크 256개를 요청 하나로 보냄) 뒤 기본 배치를 16으로 줄였다."""

    def test_default_and_override(self):
        self.assertEqual(D.dense_batch({}), 16)
        self.assertEqual(D.dense_batch({"DENSE_INDEX_BATCH": "64"}), 64)
        self.assertEqual(D.dense_batch({"DENSE_INDEX_BATCH": "x"}), 16)
        self.assertEqual(D.dense_batch({"DENSE_INDEX_BATCH": "0"}), 16)


if __name__ == "__main__":
    unittest.main()
