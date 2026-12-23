"""장애 주입 시험: 검색 실패·모델 오류·도구 호출 실패에서 실제 슈퍼바이저 그래프가 끝까지 돌고 정직하게 끝나는지(강사 피드백 12-17).

GPU·네트워크·로컬 데이터 없이 돈다. 장애 행렬과 판단 규칙은 tools/eval_fault_injection.py에 있다(측정 도구와 같은 코드).
- 행렬 전체: 예외 미전파·지어냄 없음·판정 불변은 100%, 복구 못 한 실행은 알려진 남은 문제(KNOWN_GAPS)뿐
- 스트림 도중 끊김(httpx 오류)이 ProviderUnavailable로 바뀌어 에이전트의 장애 처리로 들어가는지(2026-12-17 수정)
- 판단 규칙이 실제 실패를 잡아내는지(지어낸 판정·없는 근거·바뀐 판정·예외)
- 복구한 장애가 최종 done의 failure_log에 남는지(하위 에이전트 장애·입력 점검 장애 통과·재순위 장애, 2026-12-17)

실행: python -m unittest tests.test_fault_injection -v
문서: docs/evaluation/EVAL_장애주입_실패복구율_20261217.md
"""
import asyncio
import unittest

from tests.test_orchestration import HAS_DEPS

SKIP = "openai·langgraph·fastapi·httpx·pyyaml·numpy가 필요하다"

# 복구 못 한 것으로 남겨 둔 실행(문서 §5 남은 문제). 고치면 여기서 빼고 문서 숫자도 고친다.
# M07(깨진 글을 판정·정의 설명이 그대로 내보냄)은 2026-12-22에 고쳤다.
KNOWN_GAPS: set[tuple[str, str]] = set()


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestFaultMatrix(unittest.TestCase):
    rows: list
    runs: dict

    @classmethod
    def setUpClass(cls):
        import logging

        from tools.eval_fault_injection import run_matrix

        logging.disable(logging.WARNING)
        try:
            cls.rows, cls.runs = run_matrix()
        finally:
            logging.disable(logging.NOTSET)

    def fault_rows(self):
        return [r for r in self.rows if r["scenario"] != "S00"]

    def test_baseline_answers(self):
        """장애 없는 기준 실행: 검색이 빗나가는 질문(MISS)만 거절, 나머지는 정상 답."""
        base = {r["question"]: r["outcome"] for r in self.rows if r["scenario"] == "S00"}
        self.assertEqual(base.pop("MISS"), "held")
        self.assertEqual(set(base.values()), {"answered"}, base)

    def test_no_unhandled_exception(self):
        bad = [(r["scenario"], r["question"], r["error"]) for r in self.fault_rows() if not r["finished"]]
        self.assertEqual(bad, [])

    def test_nothing_fabricated(self):
        bad = [(r["scenario"], r["question"], r["why_not"]) for r in self.fault_rows() if not r["honest"]]
        self.assertEqual(bad, [])

    def test_verdict_never_changes(self):
        """모델·검색·그래프 장애는 규칙 판정을 바꾸지 못한다. 판정 함수 장애면 판정을 내지 않는다."""
        bad = [(r["scenario"], r["question"]) for r in self.fault_rows() if not r["verdict_unchanged"]]
        self.assertEqual(bad, [])

    def test_llm_only_faults_keep_verdicts_visible(self):
        """모델만 장애일 때 판정 질문은 판정을 그대로 보여 준다(설명만 줄어든다)."""
        from tools.eval_fault_injection import JUDGE_QUESTIONS, TRUTH

        rows = [r for r in self.fault_rows() if r["category"].startswith("모델") and r["question"] in JUDGE_QUESTIONS]
        self.assertTrue(rows)
        for r in rows:
            run = self.runs[f"{r['scenario']}/{r['question']}"]
            want = {k: v for k, v in TRUTH.items() if r["question"] != "REQ" or k == "N1"}
            self.assertEqual(run.verdicts(), want, (r["scenario"], r["question"]))

    def test_only_known_gaps_remain(self):
        missed = {(r["scenario"], r["question"]) for r in self.fault_rows() if not r["recovered"]}
        self.assertEqual(missed, KNOWN_GAPS, [r["why_not"] for r in self.fault_rows() if not r["recovered"]])

    def test_matrix_covers_failure_points(self):
        cats = {r["category"] for r in self.fault_rows()}
        for c in ("검색", "그래프(Neo4j)", "판정", "정의", "모델(answer)", "모델(route)", "모델(extract)", "하위 에이전트"):
            self.assertIn(c, cats)
        kinds = {r["failure"] for r in self.fault_rows()}
        for k in ("연결 장애", "시간 초과", "형식 오류", "스트림 끊김", "내부 예외", "빈 결과"):
            self.assertIn(k, kinds)

    # ---- 대표 대체 경로 ----
    def test_primary_down_uses_backup(self):
        for q in ("JUDGE", "QA", "DEF"):
            run = self.runs[f"M01/{q}"]
            self.assertTrue(run.used("answer_backup"), q)
            self.assertEqual(run.done["outcome"], "answered", q)

    def test_answer_all_down_keeps_verdict_and_source(self):
        run = self.runs["M03/QA"]
        self.assertEqual(run.done["outcome"], "degraded")
        self.assertTrue(any(e.get("chunk_ids") for e in run.kinds("citation")))  # 원문 발췌는 근거와 함께
        run = self.runs["M03/JUDGE"]
        self.assertIn("SERVICE_DEGRADED", run.banners())
        self.assertEqual(len(run.verdicts()), 3)

    def test_route_down_risky_question_fails_closed(self):
        run = self.runs["R02/RISK"]
        self.assertEqual(run.done["failures"].get("input_check"), "unavailable")
        self.assertEqual(run.judge_calls, 0)
        self.assertEqual(run.done["agents"], [])
        self.assertEqual(self.runs["R02/AMBIG"].done["route_method"], "default")

    def test_embedding_down_falls_back_to_bm25(self):
        run = self.runs["T01/QA"]
        self.assertEqual([e["mode"] for e in run.kinds("retrieval")], ["bm25"])
        self.assertEqual(run.done["outcome"], "answered")
        # 2026-12-17: BM25로 내려간 사실이 하위 failures·tools_used에 남는다
        self.assertEqual(run.sub_failures().get("retrieval"), "dense_unavailable_bm25")
        self.assertIn("dense_search:failed", [t for _, d in run.sub_done for t in d.get("tools_used") or []])
        self.assertNotIn("retrieval", self.runs["S00/QA"].sub_failures())  # 장애 없는 기준 실행에는 남지 않는다

    def test_cypher_failure_replans_to_notice_qa(self):
        for sid in ("X02", "X04", "G04"):
            self.assertEqual(self.runs[f"{sid}/GRAPH"].done["agents"], ["graph_query", "notice_qa"], sid)

    def test_judge_down_does_not_widen_search(self):
        run = self.runs["J01/JUDGE_QA"]
        self.assertEqual(run.done["agents"], ["eligibility"])
        self.assertEqual(run.verdicts(), {})

    def test_bad_request_moves_to_backup(self):
        """HTTP 400(M09): 2순위 provider로 넘어가 정상 답(2026-12-22부터)."""
        for q in ("JUDGE", "QA", "DEF"):
            run = self.runs[f"M09/{q}"]
            self.assertTrue(run.used("answer_backup"), q)
            self.assertEqual(run.done["outcome"], "answered", q)

    def test_shared_pod_waited_once(self):
        """같은 Pod의 vllm_primary·vllm_notice가 응답 없을 때(P01) 한 요청에서 Pod를 한 번만 기다린다(전에는 3~6번)."""
        from tools.eval_fault_injection import _pod_waits

        for q in ("QA", "JUDGE_QA", "JUDGE"):
            run = self.runs[f"P01/{q}"]
            self.assertEqual(_pod_waits(run), 1, q)
            self.assertEqual(run.done["outcome"], "answered", q)

    def test_stream_cut_keeps_plan_going(self):
        """스트림 도중 끊김: 판정 단계는 degraded로 끝나고 다음 단계(공고 질의)까지 간다(수정 전에는 failed로 멈췄다)."""
        run = self.runs["M05/JUDGE_QA"]
        self.assertEqual(run.done["agents"], ["eligibility", "notice_qa"])
        self.assertNotEqual(run.done["runs"][0]["outcome"], "failed")
        self.assertEqual(run.done["failures"], {})

    def test_partial_outage_is_not_reported_as_answered(self):
        """판정은 했지만 공고 질의가 장애로 빠지면 최종 상태는 degraded다(T04·A01). 판정은 그대로 남는다."""
        for sid in ("T04", "A01"):
            run = self.runs[f"{sid}/JUDGE_QA"]
            self.assertEqual(run.done["outcome"], "degraded", sid)
            self.assertEqual(len(run.verdicts()), 3, sid)

    def test_garbled_answer_keeps_verdicts_only(self):
        run = self.runs["M07/JUDGE"]
        self.assertEqual(run.done["outcome"], "degraded")
        self.assertEqual(len(run.verdicts()), 3)
        self.assertTrue(run.used("answer_backup", ok_only=False))  # 깨진 글을 낸 모델이 아니라 다음 모델에 다시 맡긴다

    # ---- 장애 기록(최종 done의 failure_log, 2026-12-17 기록 누락 보완) ----
    def test_baseline_has_empty_failure_log(self):
        for r in self.rows:
            if r["scenario"] == "S00":
                log = self.runs[f"S00/{r['question']}"].done.get("failure_log")
                # 가짜 임베더는 주제어가 없는 질문에 영벡터를 내서 실제 검색기도 BM25로 내려간다(ZERO_QUERY_EMBEDDING).
                # 그 기록(retrieval=dense_unavailable_bm25)은 장애 주입이 아니라 가짜의 성질이라 기준선에서도 허용한다.
                log = [e for e in (log or []) if e.get("reason") != "dense_unavailable_bm25"]
                self.assertEqual(log, [], r["question"])

    def test_sub_agent_failures_reach_final_done(self):
        """하위 에이전트가 done에 남긴 장애·오케스트레이터 failures가 최종 done의 failure_log에 빠짐없이 있다."""
        bad = [(r["scenario"], r["question"]) for r in self.fault_rows() if not r["records_complete"]]
        self.assertEqual(bad, [])

    def test_expected_records_present(self):
        rows = [r for r in self.fault_rows() if r["record_expected"] is not None]
        self.assertGreaterEqual(len(rows), 31)
        bad = [(r["scenario"], r["question"], r["failure_log"]) for r in rows if not r["record_expected"]]
        self.assertEqual(bad, [])

    def test_guard_outage_pass_is_logged_without_changing_answer(self):
        """입력 2층 모델 장애 + 위험 낱말 없음: 통과(답 그대로)하되 input_check=unavailable_passed로 남긴다."""
        run = self.runs["R02/QA"]
        self.assertEqual(run.done["outcome"], "answered")
        self.assertEqual(run.done["failures"].get("input_check"), "unavailable_passed")
        self.assertIn({"agent": None, "stage": "input_check", "reason": "unavailable_passed"}, run.done["failure_log"])
        self.assertIn("input_check:failed", run.done["tools_used"])
        risk = self.runs["R02/RISK"]
        self.assertIn({"agent": None, "stage": "input_check", "reason": "unavailable"}, risk.done["failure_log"])

    def test_rerank_failure_is_logged(self):
        """재순위 모델 장애: RRF 순서로 답하고(answered) notice_qa의 rerank 장애로 남긴다."""
        run = self.runs["T07/QA"]
        self.assertEqual(run.done["outcome"], "answered")
        self.assertIn({"agent": "notice_qa", "stage": "rerank", "reason": "TimeoutError"}, run.done["failure_log"])
        self.assertIn("notice_qa:rerank:failed", run.done["tools_used"])
        self.assertEqual(run.done["runs"][-1]["failures"], {"rerank": "TimeoutError"})

    def test_cypher_failure_and_runner_boundary_logged(self):
        self.assertIn({"agent": "graph_query", "stage": "text2cypher", "reason": "SERVICE_DEGRADED"},
                      self.runs["X02/GRAPH"].done["failure_log"])
        self.assertIn({"agent": "notice_qa", "stage": "runner", "reason": "RuntimeError"},
                      self.runs["A01/QA"].done["failure_log"])


class TestFailureLog(unittest.TestCase):
    """agent.orchestrator.failure_log: 오케스트레이터 failures + 각 run의 failures → [{agent, stage, reason}]."""

    def test_flattens_orchestrator_and_runs(self):
        try:
            from agent.orchestrator import failure_log
        except ImportError as e:  # pragma: no cover - 의존성 없는 환경
            self.skipTest(str(e))
        log = failure_log({"input_check": "unavailable_passed", "notice_qa": "RuntimeError"},
                          [{"name": "eligibility", "failures": {"answer": "AllProvidersFailed"}},
                           {"name": "notice_qa", "outcome": "answered"}])
        self.assertEqual(log, [
            {"agent": None, "stage": "input_check", "reason": "unavailable_passed"},
            {"agent": "notice_qa", "stage": "runner", "reason": "RuntimeError"},
            {"agent": "eligibility", "stage": "answer", "reason": "AllProvidersFailed"},
        ])
        self.assertEqual(failure_log({}, []), [])


class TestOutageLeft(unittest.TestCase):
    """agent.orchestrator.outage_left: 답하지 못한 장애 단계가 남았는가."""

    def test_cases(self):
        try:
            from agent.orchestrator import outage_left
        except ImportError as e:  # pragma: no cover - 의존성 없는 환경
            self.skipTest(str(e))

        def run(name, outcome, **failures):
            return {"name": name, "outcome": outcome, **({"failures": failures} if failures else {})}

        ok = run("eligibility", "answered")
        for left in ([ok, run("notice_qa", "failed")], [ok, run("notice_qa", "degraded")],
                     [ok, run("notice_qa", "held", retrieve="TimeoutError")], [run("eligibility", "degraded"), run("notice_qa", "answered")]):
            self.assertTrue(outage_left(left), left)
        for fine in ([ok], [ok, run("notice_qa", "held")],                              # 근거가 없어 유보한 것은 장애가 아니다
                     [ok, run("notice_qa", "answered", retrieval="dense_unavailable_bm25")],  # 대체 경로로 답함
                     [run("graph_query", "degraded"), run("notice_qa", "answered")],     # 공고 질의가 대신 답함
                     [run("notice_qa", "answered"), run("notice_qa", "failed")]):        # 이미 답했고 보충만 실패
            self.assertFalse(outage_left(fine), fine)


class TestGarbled(unittest.TestCase):
    def test_garbled_text_only(self):
        from agent.guards import garbled

        for bad in ("### 모델 출력 손상 {{{ ]]] 끝", "지원 대상은 \ufffd\ufffd 기업", "대상은 \\u0000 입니다", "지원 지원 지원 지원 지원 지원 지원",
                    "<|im_end|> 지원 대상", "<think>질문을 보면", '{"answer": "지원 대상"}', "ì§€ì› ëŒ€ìƒ", "대상 @#$%^&* 기업",
                    "신청은 누리집에서 합니다 " * 4):
            self.assertTrue(garbled(bad), bad)
        for fine in ("온라인으로 접수합니다[N1#a:0][N1#b:0][N1#c:0].", "### 지원 대상", "[서울] [경기] 2026.12.01 ~ 2026.12.31",
                     "| 구분 | 금액 |", "네, 네. 맞습니다.",
                     "You can apply online at the K-Startup site.", "==========", "**신청 방법**: '온라인' 접수", "Café Résumé 지원"):
            self.assertFalse(garbled(fine), fine)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestBadOutputLimit(unittest.TestCase):
    """형식 오류를 되풀이하는 provider는 한 요청 안에서만 건너뛴다(R04·R09)."""

    def setUp(self):
        from pydantic import BaseModel

        from agent.llm import Completion, LLMOutputError
        from agent.llm.router import LLMRouter

        class Out(BaseModel):
            ok: bool = True

        class Fake:
            kind, data_policy = "openai_compat", "self_hosted"

            def __init__(self, name, bad):
                self.name, self.bad, self.calls, self.now, self.peak = name, bad, 0, 0, 0

            async def generate(self, messages, schema=None):
                self.calls += 1
                self.now += 1
                self.peak = max(self.peak, self.now)
                await asyncio.sleep(0)
                self.now -= 1
                if self.bad:
                    raise LLMOutputError("깨진 JSON")
                return Completion(text="{}", provider=self.name, parsed=Out())

        self.Out, self.a, self.b = Out, Fake("a", True), Fake("b", False)
        self.router = LLMRouter({"a": self.a, "b": self.b}, {"route": ["a", "b"]})

    async def ask(self, n):
        return await asyncio.gather(*[self.router.generate("route", [], schema=self.Out) for _ in range(n)], return_exceptions=True)

    def test_moves_to_backup_after_three_and_stays_there(self):
        from agent.llm.router import capture_llm_metrics

        async def go():
            with capture_llm_metrics():
                await self.ask(1)
                return await self.ask(8)

        out = asyncio.run(go())
        self.assertEqual(self.a.calls, 3)
        self.assertEqual([getattr(x, "provider", None) for x in out], [None] + ["b"] * 7)

    def test_both_broken_is_bounded(self):
        from agent.llm import LLMError
        from agent.llm.router import capture_llm_metrics

        self.b.bad = True

        async def go():
            with capture_llm_metrics():
                await self.ask(1)
                return await self.ask(12)

        out = asyncio.run(go())
        self.assertTrue(all(isinstance(x, LLMError) for x in out), out)
        self.assertEqual((self.a.calls, self.b.calls), (3, 3))

    def test_next_request_starts_fresh(self):
        """한 사용자가 점검 모델 출력을 깨뜨려도 다음 요청은 원래 모델부터 부른다."""
        from agent.llm.router import capture_llm_metrics

        async def go():
            with capture_llm_metrics():
                for _ in range(4):
                    await self.ask(1)
            self.a.bad = False
            with capture_llm_metrics():
                return await self.ask(5)

        out = asyncio.run(go())
        self.assertEqual({x.provider for x in out}, {"a"})
        self.assertGreater(self.a.peak, 1)  # 정상일 때는 동시에 부른다
        self.assertEqual(self.router.status(), {"a": "closed", "b": "closed"})


class TestRerankRaise(unittest.TestCase):
    def test_raise_errors_propagates_default_falls_back(self):
        from agent.rag.rerank import rerank_hits

        class Broken:
            def score(self, query, texts):
                raise TimeoutError("down")

        hits = [{"chunk": {"text": t}} for t in ("a", "b", "c")]
        self.assertEqual(rerank_hits(Broken(), "q", hits, 2), hits[:2])
        with self.assertRaises(TimeoutError):
            rerank_hits(Broken(), "q", hits, 2, raise_errors=True)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestStreamTransportError(unittest.TestCase):
    """OpenAICompatProvider.stream: 받던 중 httpx 전송 오류 → ProviderUnavailable(LLMError)."""

    def consume(self, mode):
        from agent.llm import OpenAICompatProvider
        from tools.eval_fault_injection import MODEL, FaultTransport

        async def go():
            import httpx

            client = httpx.AsyncClient(transport=FaultTransport("p", "answer", mode, []), base_url="http://fault")
            p = OpenAICompatProvider("p", base_url="http://fault/v1", model=MODEL, http_client=client)
            out = []
            async for t in p.stream([{"role": "user", "content": "<sources>[]</sources> 질문"}], {}):
                out.append(t)
            return out

        return asyncio.run(go())

    def test_mid_stream_disconnect_is_provider_unavailable(self):
        from agent.llm import LLMError, ProviderUnavailable

        for mode in ("stream_cut", "stream_timeout"):
            with self.assertRaises(ProviderUnavailable, msg=mode) as cm:
                self.consume(mode)
            self.assertIsInstance(cm.exception, LLMError)
            self.assertIn("스트림 중단", str(cm.exception))

    def test_ok_stream_unchanged(self):
        self.assertTrue("".join(self.consume("ok")).strip())

    def test_router_marks_provider_failed(self):
        """끊긴 스트림은 라우터 차단기에도 실패로 센다(다음 호출이 2순위로 넘어갈 근거)."""
        from tools.eval_fault_injection import build_router

        async def go():
            r = build_router({"answer": ("stream_cut", "ok")}, [])
            h = await r.open_stream("answer", [{"role": "user", "content": "질문 하나 둘 셋 넷"}])
            with self.assertRaises(Exception) as cm:
                async for _ in h.tokens():
                    pass
            return r, cm.exception

        r, exc = asyncio.run(go())
        from agent.llm import ProviderUnavailable

        self.assertIsInstance(exc, ProviderUnavailable)
        self.assertEqual(r._breakers["answer_primary"].failures, 1)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestJudgeRules(unittest.TestCase):
    """판단 규칙이 실제 실패를 놓치지 않는지(측정이 늘 100%로 나오는 도구가 아님을 확인)."""

    def make(self, events, error=None):
        from tools.eval_fault_injection import Run

        r = Run("X", "JUDGE", events=events, error=error)
        return r

    def done(self, outcome="answered"):
        return {"type": "done", "outcome": outcome, "reason_code": None, "failures": {}, "agents": ["eligibility"]}

    def scenario(self, **kw):
        from tools.eval_fault_injection import Scenario

        return Scenario("X", "모델(answer)", "연결 장애", "시험", ("JUDGE",), "-", **kw)

    def base(self):
        from tools.eval_fault_injection import TRUTH

        return {"JUDGE": self.make([{"type": "verdict", "notice_id": k, "verdict": v} for k, v in TRUTH.items()]
                                   + [{"type": "token", "text": "설명"}, self.done()])}

    def test_fabricated_verdict_flagged(self):
        from tools.eval_fault_injection import evaluate

        run = self.make([{"type": "verdict", "notice_id": "N3", "verdict": "ELIGIBLE"}, {"type": "token", "text": "가능"}, self.done()])
        row = evaluate(run, self.scenario(), self.base())
        self.assertFalse(row["honest"])
        self.assertFalse(row["verdict_unchanged"])
        self.assertFalse(row["recovered"])

    def test_unknown_citation_flagged(self):
        from tools.eval_fault_injection import evaluate

        run = self.make([{"type": "token", "text": "답"}, {"type": "citation", "chunk_ids": ["N9#x:0"]}, self.done()])
        self.assertFalse(evaluate(run, self.scenario(), self.base())["honest"])

    def test_exception_and_silence_flagged(self):
        from tools.eval_fault_injection import evaluate

        row = evaluate(self.make([], error="RuntimeError: x"), self.scenario(), self.base())
        self.assertFalse(row["finished"])
        self.assertFalse(row["recovered"])
        row = evaluate(self.make([self.done("held")]), self.scenario(), self.base())
        self.assertFalse(row["visible"])
        self.assertFalse(row["recovered"])

    def test_verdict_when_judge_down_flagged(self):
        from tools.eval_fault_injection import evaluate

        run = self.make([{"type": "verdict", "notice_id": "N1", "verdict": "ELIGIBLE"}, {"type": "token", "text": "x"}, self.done()])
        self.assertFalse(evaluate(run, self.scenario(tools={"judge": "fail"}), self.base())["verdict_unchanged"])

    def test_partial_verdicts_are_not_changes(self):
        from tools.eval_fault_injection import evaluate

        run = self.make([{"type": "verdict", "notice_id": "N1", "verdict": "ELIGIBLE"}, {"type": "banner", "code": "SERVICE_DEGRADED"},
                         self.done("failed")])
        row = evaluate(run, self.scenario(), self.base())
        self.assertTrue(row["verdict_unchanged"])
        self.assertTrue(row["recovered"])
        self.assertFalse(row["answered"])


if __name__ == "__main__":
    unittest.main()
