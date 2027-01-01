"""물은 것이 공고에 적혀 있는지 답변과 나란히 확인(2027-01-02)하고, 빠진 접수처를 원문 그대로 붙인다. 모델 없이 돈다."""
import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from agent import answer_facts as F
from agent import evidence_check as E
from tests.test_notice_qa_crag import HAS_DEPS, run
from tests.test_notice_qa_single import StreamRouter


def reply(text):
    return json.dumps({"ask": "a", "best": [1], "says": "b", "reply": text}, ensure_ascii=False)


class TestParse(unittest.TestCase):
    def test_not_written(self):
        for t in ("없음: 관리비만 있습니다.", "내용: 지원 금액은 공고에 명시되어 있지 않습니다.", "내용: 비용에 대한 언급이 없습니다.",
                  "안 된다: 체납 여부에 대한 언급이 없습니다.", "내용: 공고문에서 확인"):
            self.assertIs(E.parse(reply(t)), True, t)

    def test_written(self):
        for t in ("내용: 최대 1억 원을 지원합니다.", "안 된다: 휴업 중인 기업은 제외됩니다.", "된다: 업력 7년 이내입니다.",
                  "안 된다: 시흥시 기업만 대상이고 다른 지역은 포함되지 않습니다."):
            self.assertIs(E.parse(reply(t)), False, t)

    def test_unreadable_decides_nothing(self):
        for t in ("", "모르겠습니다", "{깨진", "[]", '{"reply": 3}', '{"ask": "a"}', '{"reply": ""}'):
            self.assertIsNone(E.parse(t), t)


class TestSelectionCriteria(unittest.TestCase):
    def test_only_when_no_selection_word_is_written(self):
        q = "참여기업은 어떤 기준으로 뽑아?"
        self.assertEqual(F.asked_value_absent(q, ["고용보험 피보험자 10인 이상 기업"]), "selection")
        for text in ("선착순 50개사", "서류 검토 후 개별 연락", "선정절차: 접수 → 평가"):
            self.assertIsNone(F.asked_value_absent(q, [text]), text)
        self.assertIsNone(F.asked_value_absent("몇 명 기준으로 신청할 수 있어?", ["10인 이상"]))


class CheckRouter(StreamRouter):
    """원문 확인(generate)의 답과 걸리는 시간을 정한다."""

    def __init__(self, pieces_fn, answer, delay=0.0):
        super().__init__(pieces_fn)
        self.answer, self.delay, self.checked = answer, delay, 0

    async def generate(self, role, messages, schema=None):
        self.checked += 1
        await asyncio.sleep(self.delay)
        if isinstance(self.answer, Exception):
            raise self.answer
        return SimpleNamespace(text=self.answer)


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestInAnswer(unittest.TestCase):
    def ask(self, answer, delay=0.0, **env):
        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        r = CheckRouter(lambda _: ["사업화 자금 최대 1억 원을 ", "지원합니다 [1]. ", "자세한 내용은 공고 원문에서 확인해 주세요."], answer, delay)
        with mock.patch.dict(os.environ, env):
            ev = run(build_notice_qa(retriever(), r, META.get, lambda: {"N1", "N2"}, crag="single"), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        return r, ev[-1], "".join(e.get("text", "") for e in ev if e["type"] == "token")

    def test_not_written_abstains_before_any_text(self):
        for delay in (0.0, 0.05):
            _, done, text = self.ask(reply("없음: 다른 이야기입니다."), delay)
            self.assertEqual((done["outcome"], done["reason_code"]), ("held", "NO_EVIDENCE"))
            self.assertNotIn("1억 원을 지원합니다", text)
            self.assertEqual(done["failures"]["answer"], "evidence_check:not_written")

    def test_written_or_failed_check_keeps_the_answer(self):
        for answer in (reply("내용: 최대 1억 원"), "읽을 수 없는 글", RuntimeError("down")):
            r, done, text = self.ask(answer, 0.02)
            self.assertEqual((r.checked, done["outcome"]), (1, "answered"))
            self.assertIn("1억 원", text)

    def test_slow_check_does_not_hold_the_answer(self):
        with mock.patch.object(E.not_written, "__defaults__", (0.05,)):
            _, done, text = self.ask(reply("없음: x"), 5)
        self.assertEqual(done["outcome"], "answered")
        self.assertIn("1억 원", text)

    def test_can_be_turned_off(self):
        r, done, _ = self.ask(reply("없음: x"), NOTICE_QA_EVIDENCE_CHECK="0")
        self.assertEqual((r.checked, done["outcome"]), (0, "answered"))


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestDetailLines(unittest.TestCase):
    TEXT = "신청서를 작성하여 이메일로 접수합니다. 이메일: apply@example.org"

    def ask(self, **env):
        from agent.agents import build_notice_qa
        from agent.rag import HybridRetriever
        from tools.graphrag.search import BM25

        ch = [{"chunk_id": "N1#apply_method:0", "notice_id": "N1", "section": "apply_method", "order": 0, "text": self.TEXT, "title": "시험 공고"}]
        r = CheckRouter(lambda _: ["신청은 이메일로 접수합니다 [1]."], reply("내용: 이메일 접수"))
        with mock.patch.dict(os.environ, env):
            ev = run(build_notice_qa(HybridRetriever(ch, BM25(ch), None, None), r, lambda _: {"title": "시험 공고"}, lambda: {"N1"}, crag="single"),
                     "신청은 어떻게 해?", notice_ids=["N1"])
        return ev[-1], "".join(e.get("text", "") for e in ev if e["type"] == "token")

    def test_missing_address_is_quoted_from_the_source(self):
        done, text = self.ask()
        self.assertEqual(done["outcome"], "answered")
        self.assertIn("apply@example.org", text)
        self.assertNotIn("apply@example.org", self.ask(NOTICE_QA_DETAIL_LINES="0")[1])


if __name__ == "__main__":
    unittest.main()
