"""코드·웹·문서가 같은 약속을 쓰는지 본다(agent/events.py, docs/api). 네트워크·데이터 없이 돈다."""
import ast
import re
import subprocess
import unittest
from pathlib import Path

from tests.test_notice_qa_crag import HAS_DEPS

ROOT = Path(__file__).resolve().parents[1]
SENDERS = ("agent/graph.py", "agent/orchestrator.py", "agent/agents/definition.py", "agent/agents/notice_qa.py",
           "agent/agents/graph_query.py", "api/routers/chat.py")


def sent_events():
    """(파일:줄, 이벤트, 적은 필드, 펼친 dict가 있나). _emit("x", 필드=...)와 {"type": "x", ...}를 읽는다."""
    for f in SENDERS:
        for n in ast.walk(ast.parse((ROOT / f).read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_emit" and n.args and isinstance(n.args[0], ast.Constant):
                yield f"{f}:{n.lineno}", n.args[0].value, {k.arg for k in n.keywords if k.arg}, any(k.arg is None for k in n.keywords)
            elif isinstance(n, ast.Dict):
                d = {k.value: v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
                if isinstance(d.get("type"), ast.Constant):
                    yield f"{f}:{n.lineno}", d["type"].value, set(d) - {"type"}, None in n.keys


class TestEventContract(unittest.TestCase):
    def test_senders_follow_the_contract(self):
        from agent.events import EVENTS

        seen = set()
        for where, kind, fields, spread in sent_events():
            with self.subTest(where, kind=kind):
                self.assertIn(kind, EVENTS, "agent/events.py에 없는 이벤트")
                e = EVENTS[kind]
                self.assertLessEqual(fields, set(e.required) | set(e.optional), "agent/events.py에 없는 필드")
                if not spread:
                    self.assertLessEqual(set(e.required), fields, "늘 있어야 할 필드가 빠졌다")
            seen.add(kind)
        self.assertEqual(seen, set(EVENTS), "아무도 보내지 않는 이벤트가 명세에 있다")

    def test_every_sender_file_is_checked(self):
        """이벤트를 내는 파일이 새로 생기면 SENDERS에 넣는다."""
        found = {p.relative_to(ROOT).as_posix() for d in ("agent", "api") for p in (ROOT / d).rglob("*.py")
                 if re.search(r'\b_emit\(|yield \{\s*"type":', p.read_text(encoding="utf-8"))}
        self.assertLessEqual(found, set(SENDERS))

    def test_web_reads_the_same_events(self):
        from agent.events import EVENTS

        src = (ROOT / "web/lib/chat.ts").read_text(encoding="utf-8")
        body = src[src.index("export function buildTurn"):]
        self.assertEqual(set(re.findall(r'case "([a-z_]+)":', body)), {k for k, e in EVENTS.items() if e.web})

    def test_banner_and_outcome_codes(self):
        from agent import templates
        from agent.events import BANNERS, OUTCOMES

        codes = {m for f in SENDERS for m in re.findall(r'"banner",\s*(?:"code":|code=)\s*"([A-Z_]+)"', (ROOT / f).read_text(encoding="utf-8"))}
        self.assertEqual(codes, set(BANNERS))
        labels = (ROOT / "web/lib/chatLabels.ts").read_text(encoding="utf-8")
        web = labels[labels.index("export const OUTCOME"):]
        self.assertEqual(set(re.findall(r"^  ([a-z]+):", web[:web.index("};")], re.MULTILINE)), set(OUTCOMES))
        self.assertLessEqual(set(templates.OUTCOME.values()), set(OUTCOMES))

    def test_agent_requests(self):
        """오케스트레이터가 하위 에이전트에 넘기는 값이 명세와 같다."""
        from agent.events import REQUESTS

        tree = ast.parse((ROOT / "agent/orchestrator.py").read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_request")
        keys = {k.value for n in ast.walk(fn) if isinstance(n, ast.Dict) for k in n.keys if isinstance(k, ast.Constant)}
        keys |= {n.slice.value for n in ast.walk(fn) if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store)}
        self.assertEqual(keys, {f for fields in REQUESTS.values() for f in fields})


class TestDocLinks(unittest.TestCase):
    def test_index_links_exist(self):
        """문서 목차·ADR·API 명세의 상대 링크가 실제 파일을 가리킨다."""
        from urllib.parse import unquote

        docs = ROOT / "docs"
        for page in [docs / "README.md", docs / "MOVED.md", *(docs / "adr").glob("*.md"), *(docs / "api").glob("*.md"), *(docs / "evaluation/summary").glob("*.md")]:
            text = page.read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", text):
                if "://" not in link:
                    with self.subTest(page.name, link=link):
                        self.assertTrue((page.parent / unquote(link)).exists())

    def test_no_loose_docs(self):
        """문서는 폴더에 넣는다. docs/ 바로 아래에는 목차와 옛 경로 대조표만 둔다."""
        self.assertEqual({p.name for p in (ROOT / "docs").glob("*.md")}, {"README.md", "MOVED.md"})

    def test_every_measurement_is_in_a_summary(self):
        """측정 문서는 모두 주제별 요약에 연결돼 있다. 새 측정을 요약에서 빠뜨리면 실패한다."""
        from urllib.parse import unquote

        evaluation = ROOT / "docs/evaluation"
        pages = [p.read_text(encoding="utf-8") for p in (evaluation / "summary").glob("*.md")]
        linked = {unquote(name) for page in pages for name in re.findall(r"\]\(\.\./([^/)#]+\.md)", page)}
        tracked = subprocess.check_output(
            ["git", "ls-files", "--", "docs/evaluation/*.md"], cwd=ROOT, text=True, encoding="utf-8"
        ).splitlines()
        tracked_measurements = {
            Path(name).name for name in tracked
            if Path(name).parent.as_posix() == "docs/evaluation"
        }
        self.assertEqual(tracked_measurements - linked, set())

    def test_every_adr_is_in_the_index(self):
        adr = ROOT / "docs/adr"
        self.assertEqual({p.name for p in adr.glob("0*.md")}, set(re.findall(r"^\| \[\d+\]\(([^)]+)\)", (adr / "README.md").read_text(encoding="utf-8"), re.MULTILINE)))


@unittest.skipUnless(HAS_DEPS, "fastapi 등이 필요하다")
class TestDocsMatchCode(unittest.TestCase):
    def test_docs_api_is_up_to_date(self):
        from tools.export_contracts import stale

        self.assertEqual(stale(), [], "python tools/export_contracts.py를 돌려 docs/api를 다시 만든다")


if __name__ == "__main__":
    unittest.main()
