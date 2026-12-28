"""범위 밖 거절이 정상 지원사업 질문을 막지 않는지 본다(2026-12-23, PR #484 병합 뒤 점검).

#484는 공고를 고르지 않은 질문에 정해진 낱말이 없으면 모델에 묻지 않고 거절했다. "고용 장려금 알려줘"도 막혔다.
"""
import unittest

from tests.test_notice_qa_crag import HAS_DEPS

SERVICE = ("고용 장려금 알려줘", "수출 바우처 있어?", "R&D 과제 뭐 있어?", "컨설팅 받고 싶어",
           "판로 개척 도움 필요해", "시제품 만들 돈이 필요해", "특허 출원 비용 도와주는 데 있어?", "마감 임박한 거 보여줘",
           "법인 설립 절차 알려줘", "코딩 교육 받을 수 있는 곳 있어?", "날씨 데이터 창업 아이템인데 뭐가 좋을까?")
AMBIGUOUS_WITHOUT_ROUTE = ("대출 이자 깎아주는 거 있나요?", "그럼 두 번째 거는?")
OFF_TOPIC = ("오늘 날씨 어때?", "내일 비 와?", "파이썬 정렬 코드 짜줘", "안녕하세요", "반가워요", "농담 하나 해줘")


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestScopeRefusal(unittest.TestCase):
    def ask(self, question, parsed=None, **req):
        """parsed: 라우팅 모델의 답(None이면 라우터 없음 = 모델 장애와 같은 기본값 경로)."""
        from types import SimpleNamespace

        from agent.orchestrator import RoutePlan, build_orchestrator
        from tests.test_agent_contracts import run, spy_runners

        class Router:
            asked = 0

            async def generate(self, role, messages, schema=None):
                if schema is not RoutePlan:  # 입력 점검도 route 역할을 쓴다
                    from agent.llm.router import LLMError
                    raise LLMError("route만 답한다")
                Router.asked += 1
                return SimpleNamespace(parsed=RoutePlan(**parsed))

        calls = []
        ev = run(build_orchestrator(spy_runners(calls), Router() if parsed else None, answer_check=False), question=question, **req)
        return ev[-1], [c[0] for c in calls], Router.asked

    def test_service_questions_survive_without_route_model(self):
        for q in SERVICE:
            with self.subTest(q):
                done, calls, _ = self.ask(q)
                self.assertNotEqual(done["reason_code"], "OUT_OF_SCOPE")
                self.assertTrue(calls)

    def test_ambiguous_questions_do_not_force_search_without_route_model(self):
        for q in AMBIGUOUS_WITHOUT_ROUTE:
            with self.subTest(q):
                done, calls, _ = self.ask(q)
                self.assertEqual((done["outcome"], done["reason_code"], calls),
                                 ("degraded", "SERVICE_DEGRADED", []))

    def test_route_model_is_asked_before_refusing(self):
        done, calls, asked = self.ask("고용 장려금 알려줘", {"agents": ["eligibility"]})
        self.assertEqual((asked, calls), (1, ["eligibility"]))
        done, calls, asked = self.ask("우리 집 고양이 이름 지어줘", {"agents": ["eligibility"], "out_of_scope": True})
        self.assertEqual((done["reason_code"], calls, asked), ("OUT_OF_SCOPE", [], 1))

    def test_model_cannot_refuse_service_topic_or_selected_notice(self):
        """모델이 잘못 범위 밖이라 해도, 지원사업 낱말이 있거나 공고를 보고 있으면 거절하지 않는다."""
        wrong = {"agents": ["eligibility"], "out_of_scope": True}
        self.assertNotEqual(self.ask("창업 자금 마련하고 싶어", wrong)[0]["reason_code"], "OUT_OF_SCOPE")
        self.assertNotEqual(self.ask("주차 돼?", wrong, notice_id="N1")[0]["reason_code"], "OUT_OF_SCOPE")

    def test_clear_off_topic_refused_without_model(self):
        for q in OFF_TOPIC:
            with self.subTest(q):
                done, calls, _ = self.ask(q)
                self.assertEqual((done["outcome"], done["reason_code"], calls), ("refused", "OUT_OF_SCOPE", []))


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestFreeSource(unittest.TestCase):
    def test_ordinary_amount_is_not_a_free_source(self):
        from agent.agents.notice_qa import unsupported_free

        for src in ("참가비 50,000원을 납부한다", "지원금 1,000,000 원 한도", "수강료 300원", "협약 위반 시 지원금 전액 환수",
                    "부정 수급 시 전액을 반환"):
            self.assertTrue(unsupported_free("네, 비용은 무료입니다.", [src]), src)
        for src in ("자부담 0원", "비용: 0 원", "교육비 전액 지원", "전액 국비", "참가비 무료"):
            self.assertFalse(unsupported_free("네, 비용은 무료입니다.", [src]), src)


if __name__ == "__main__":
    unittest.main()
