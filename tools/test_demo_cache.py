"""저장된 응답 도구 시험(네트워크 없음). 실행: python -m unittest tools.test_demo_cache"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_cache as D

RESULT = {"notice_id": "T:1", "title": "시험 <공고>", "verdict": "NEEDS_CHECK", "detail_url": "https://example.test/1",
          "conditions": [{"status": "SATISFIED", "reason": "서울", "evidence": "지역=서울"}]}
LIST = {"evaluated": 1, "counts": {"NEEDS_CHECK": 1}, "results": [RESULT], "meta": {"data_as_of": {"BIZINFO": "2026-11-30"}, "disclaimer": "참고용입니다."}}
ONE = {"notice_id": "T:1", "result": {**RESULT, "verdict": "NOT_ELIGIBLE", "conditions": [{"status": "UNSATISFIED", "reason": "지역 다름"}]}}
EVENTS = [{"type": "verdict", **RESULT, "conditions": None}, {"type": "token", "text": "답 "}, {"type": "token", "text": "본문"},
          {"type": "done", "outcome": "degraded", "provider": None}]


def sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)


def fake(calls, events=EVENTS, found=LIST, one=ONE):
    def call(api, path, body):
        calls.append((path, body))
        if path == "/api/chat":
            return sse([{k: v for k, v in e.items() if v is not None or k == "provider"} for e in events])
        return json.dumps(found if path == "/api/eligibility" else one)
    return call


class DemoCacheTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.file = Path(d.name) / "demo_cache.jsonl"

    def save(self, items):
        self.file.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")

    def replay(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = D.main(["replay", "--file", str(self.file), *args])
        return rc, out.getvalue()

    def test_build_uses_only_fake_profile_and_marks_items(self):
        calls = []
        items = D.build("http://127.0.0.1:8000", None, fake(calls))
        self.assertTrue(all(i["label"] == "저장된 응답" and i["not_for_evaluation"] is True for i in items))
        self.assertTrue(all(b["profile"] == D.PROFILE for _, b in calls if "profile" in b))
        self.assertIn("/api/eligibility/T:1", [p for p, _ in calls])

    def test_build_refuses_remote_api(self):
        for api in ("https://api.example.test", "http://127.0.0.1.example.test:8000"):
            with self.assertRaises(D.DemoError):
                D.build(api, None, lambda *a: self.fail("불러서는 안 된다"))

    def test_build_rejects_broken_or_empty_answers(self):
        for kw in ({"events": EVENTS[:-1]}, {"events": [{"type": "error"}]}, {"found": {**LIST, "results": []}}, {"one": {"notice_id": "T:1"}}):
            with self.assertRaises(D.DemoError):
                D.build("http://localhost:8000", None, fake([], **kw))

    def test_replay_shows_label_on_every_item(self):
        self.save(D.build("http://localhost:8000", None, fake([])))
        rc, out = self.replay()
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("[저장된 응답 ·"), 4)
        for x in ("답 본문", "[조건 미충족] 시험", "미충족: 지역 다름", "BIZINFO 2026-11-30", "참고용입니다."):
            self.assertIn(x, out)
        self.assertIn("없음(규칙 문장)", out)

    def test_html_has_label_escapes_text_and_needs_no_network(self):
        self.save(D.build("http://localhost:8000", None, fake([])))
        page = self.file.with_suffix(".html")
        self.assertEqual(self.replay("--html", str(page))[0], 0)
        text = page.read_text(encoding="utf-8")
        self.assertEqual(text.count("평가 점수에 쓰지 않음"), 5)
        self.assertIn("시험 &lt;공고&gt;", text)
        for x in ("<script", "src=", "<link", "url("):
            self.assertNotIn(x, text)

    def test_edited_or_missing_file_fails(self):
        self.assertEqual(self.replay()[0], 1)
        items = D.build("http://localhost:8000", None, fake([]))
        items[0]["response"]["counts"] = {"ELIGIBLE": 1}
        self.save(items)
        self.assertEqual(self.replay()[0], 1)


if __name__ == "__main__":
    unittest.main()
