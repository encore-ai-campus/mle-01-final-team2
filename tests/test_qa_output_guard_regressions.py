"""Offline regressions for QA qualification claims and citation validation."""

import json
import re
import unittest

from agent.agents.notice_qa import qa_output_guard
from agent.guards import asks_personal_eligibility, sentence_guard


class QAOutputGuardRegressionTests(unittest.TestCase):
    def setUp(self):
        self.known = {"N1#eligibility_api:0"}
        self.personal_question = "\ucc3d\uc5c5\ud55c \uc9c0 2\ub144 \ub410\ub294\ub370 \uc774 \uacf5\uace0 \uc2e0\uccad\ud560 \uc218 \uc788\uc5b4?"
        self.verdict_not_eligible = {"N1": {"verdict": "NOT_ELIGIBLE", "title": "Notice N1"}}
        self.verdict_unknown = {"N1": {"verdict": "UNKNOWN", "title": "Notice N1"}}
        self.verdict_eligible = {"N1": {"verdict": "ELIGIBLE", "title": "Notice N1"}}

    def test_not_eligible_verdict_blocks_target_assertion(self):
        answer = "\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4.[N1#eligibility_api:0]"

        self.assertEqual(qa_output_guard(answer, self.known, self.personal_question,
                                         self.verdict_not_eligible), "contradiction")

    def test_unknown_verdict_blocks_application_positive(self):
        answer = "\uc2e0\uccad\ud560 \uc218 \uc788\uc2b5\ub2c8\ub2e4.[N1#eligibility_api:0]"

        self.assertEqual(qa_output_guard(answer, self.known, self.personal_question,
                                         self.verdict_unknown), "contradiction")

    def test_missing_verdict_blocks_personal_qualification_claim(self):
        answer = "\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4.[N1#eligibility_api:0]"

        self.assertEqual(qa_output_guard(answer, self.known, self.personal_question, {}), "contradiction")

    def test_general_notice_target_description_is_allowed(self):
        answer = "\uc9c0\uc6d0 \ub300\uc0c1\uc740 \uc5c5\ub825 7\ub144 \uc774\ub0b4 \ucc3d\uc5c5\uae30\uc5c5\uc785\ub2c8\ub2e4.[N1#eligibility_api:0]"
        question = "\uc774 \uc0ac\uc5c5 \uc9c0\uc6d0 \ub300\uc0c1\uc740 \ub204\uad6c\uc57c?"

        self.assertFalse(asks_personal_eligibility(question))
        self.assertIsNone(qa_output_guard(answer, self.known, question, {}))

    def test_eligible_verdict_allows_matching_cited_explanation(self):
        answer = "\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4.[N1#eligibility_api:0]"

        self.assertTrue(asks_personal_eligibility(self.personal_question))
        self.assertIsNone(qa_output_guard(answer, self.known, self.personal_question,
                                          self.verdict_eligible))

    def test_eligible_verdict_without_matching_citation_does_not_authorize_claim(self):
        answer = "\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4."

        self.assertEqual(qa_output_guard(answer, self.known, self.personal_question,
                                         self.verdict_eligible), "contradiction")

    def test_standard_positive_phrase_conflicts_with_not_eligible(self):
        answer = "\uc2e0\uccad\ud560 \uc218 \uc788\uc2b5\ub2c8\ub2e4.[N1#eligibility_api:0]"

        self.assertEqual(sentence_guard(answer, self.known, True, self.verdict_not_eligible),
                         "contradiction")

    def test_invalid_numeric_citations_are_blocked(self):
        for citation in ("[0]", "[1]"):
            with self.subTest(citation=citation):
                answer = f"\uc628\ub77c\uc778\uc73c\ub85c \uc811\uc218\ud569\ub2c8\ub2e4.{citation}"
                self.assertEqual(sentence_guard(answer, self.known, False), "citation")

    def test_unknown_chunk_id_is_blocked(self):
        answer = "\uc628\ub77c\uc778\uc73c\ub85c \uc811\uc218\ud569\ub2c8\ub2e4.[N1#missing:9]"

        self.assertEqual(sentence_guard(answer, self.known, False), "citation")

    def test_valid_citation_remains_allowed(self):
        answer = "\uc628\ub77c\uc778\uc73c\ub85c \uc811\uc218\ud569\ub2c8\ub2e4.[N1#eligibility_api:0]"

        self.assertIsNone(sentence_guard(answer, self.known, False))

    def test_bracketed_title_and_leading_list_number_remain_allowed(self):
        for answer in (
            "[\uccad\ub144\ucc3d\uc5c5 \uc9c0\uc6d0\uc0ac\uc5c5] \uc2e0\uccad \uc808\ucc28\ub97c \ud655\uc778\ud569\ub2c8\ub2e4.",
            "[1] \uc2e0\uccad \uc11c\ub958\ub97c \uc81c\ucd9c\ud569\ub2c8\ub2e4.",
            "\uc81c1\ud56d [1] \uc2e0\uccad \uc11c\ub958\ub97c \uc81c\ucd9c\ud569\ub2c8\ub2e4.",
        ):
            with self.subTest(answer=answer):
                self.assertIsNone(sentence_guard(answer, self.known, False))

    def test_evidence_insufficiency_abstention_is_allowed(self):
        answer = "\uacf5\uace0 \uc6d0\ubb38\uc5d0\uc11c \ud655\uc778\ud574 \uc8fc\uc138\uc694."

        self.assertIsNone(qa_output_guard(answer, set(), self.personal_question, {}))

    def test_streamed_and_extractive_paths_share_guard_result(self):
        answer = "\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4.[N1#eligibility_api:0]"
        stream_result = qa_output_guard(answer, self.known, self.personal_question, self.verdict_unknown)
        extractive_result = qa_output_guard(answer, self.known, self.personal_question, self.verdict_unknown)

        self.assertEqual(stream_result, "contradiction")
        self.assertEqual(stream_result, extractive_result)


class QAStreamingGuardIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def run_mock_answer(self, question, response, eligibility_verdicts=None):
        from agent.agents import build_notice_qa
        from agent.agents.notice_qa import run_qa
        from tests.test_notice_qa_crag import FakeRouter
        from tests.test_orchestration import META, retriever

        class Stream:
            provider, degraded, fallback_depth = "mock", False, 0

            def __init__(self, text):
                self.text = text
                self.usage = {}

            async def tokens(self):
                yield self.text

        class Router(FakeRouter):
            async def open_stream(self, role, messages):
                sources = json.loads(re.search(r"<sources>(.*)</sources>", messages[-1]["content"], re.DOTALL)[1])
                return Stream(response.replace("{ID}", sources[0]["id"]))

        router = Router(lambda _question, sources: {c["id"]: "relevant" for c in sources})
        graph = build_notice_qa(retriever(), router, META.get, lambda: {"N1", "N2"}, crag="v1", expand=False)
        request = {"question": question, "notice_ids": ["N1"]}
        if eligibility_verdicts is not None:
            request["eligibility_verdicts"] = eligibility_verdicts
        events = [event async for event in run_qa(graph, request)]
        return events

    async def test_streamed_qa_blocks_target_claim_conflicting_with_verdict(self):
        question = ("\ucc3d\uc5c5\ud55c \uc9c0 2\ub144 \ub410\ub294\ub370 "
                    "\uc774 \uacf5\uace0 \uc2e0\uccad\ud560 \uc218 \uc788\uc5b4?")
        events = await self.run_mock_answer(
            question,
            "\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4.[{ID}]",
            {"N1": {"verdict": "NOT_ELIGIBLE", "title": "Notice N1"}},
        )

        self.assertEqual(events[-1]["reason_code"], "OUTPUT_BLOCKED")
        self.assertNotIn("\uc2e0\uccad \ub300\uc0c1\uc5d0 \ud574\ub2f9\ud569\ub2c8\ub2e4.",
                         "".join(e.get("text", "") for e in events if e["type"] == "token"))

    async def test_streamed_qa_does_not_turn_needs_check_into_not_eligible(self):
        question = ("\ucc3d\uc5c5\ud55c \uc9c0 2\ub144 \ub410\ub294\ub370 "
                    "\uc774 \uacf5\uace0 \uc2e0\uccad\ud560 \uc218 \uc788\uc5b4?")
        events = await self.run_mock_answer(
            question,
            "\uc2e0\uccad\ud560 \uc218 \uc5c6\uc2b5\ub2c8\ub2e4.[{ID}]",
            {"N1": {"verdict": "NEEDS_CHECK", "title": "Notice N1", "reasons": ["MISSING_INPUT"]}},
        )

        self.assertEqual(events[-1]["reason_code"], "OUTPUT_BLOCKED")
        self.assertNotIn("\uc2e0\uccad\ud560 \uc218 \uc5c6\uc2b5\ub2c8\ub2e4.",
                         "".join(e.get("text", "") for e in events if e["type"] == "token"))

    async def test_streamed_qa_does_not_supplement_an_invalid_numeric_citation(self):
        events = await self.run_mock_answer(
            "\uc2e0\uccad \ubc29\ubc95\uc740?",
            "\uc628\ub77c\uc778\uc73c\ub85c \uc811\uc218\ud569\ub2c8\ub2e4.[0]",
        )

        self.assertEqual(events[-1]["reason_code"], "OUTPUT_BLOCKED")
        citation = next(event for event in events if event["type"] == "citation")
        self.assertEqual(citation["actual_chunk_ids"], [])
        self.assertEqual(citation["supplemental_chunk_ids"], [])


class OrchestratorEligibilityHandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_notice_qa_receives_preceding_eligibility_verdict(self):
        from agent.orchestrator import build_orchestrator, run_orchestrated

        captured = {}

        async def eligibility(_request):
            yield {"type": "verdict", "notice_id": "N1", "title": "Notice N1",
                   "verdict": "NOT_ELIGIBLE", "reasons": []}
            yield {"type": "done", "outcome": "answered", "reason_code": None,
                   "tools_used": ["judge"]}

        async def notice_qa(request):
            captured.update(request)
            yield {"type": "done", "outcome": "answered", "reason_code": None,
                   "tools_used": ["answer"]}

        async def unused(_request):
            yield {"type": "done", "outcome": "answered", "reason_code": None,
                   "tools_used": []}

        graph = build_orchestrator({"eligibility": eligibility, "notice_qa": notice_qa,
                                    "definition": unused, "graph_query": unused})
        request = {
            "question": ("\ucc3d\uc5c5\ud55c \uc9c0 2\ub144 \ub410\ub294\ub370 \uc774 \uacf5\uace0 "
                         "\uc2e0\uccad\ud560 \uc218 \uc788\uc5b4? \ub9c8\uac10\uc77c\ub3c4 \uc54c\ub824\uc918."),
            "notice_id": "N1",
        }

        _events = [event async for event in run_orchestrated(graph, request)]

        self.assertEqual(captured["eligibility_verdicts"],
                         {"N1": {"verdict": "NOT_ELIGIBLE", "title": "Notice N1", "reasons": []}})


if __name__ == "__main__":
    unittest.main()
