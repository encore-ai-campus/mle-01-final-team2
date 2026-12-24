"""공고 질의 CRAG v2(모델 3단계 근거 판정·모호 보충·지식 정제·거절 링크)와 평가 도구(tools/eval_crag.py) 시험.
네트워크·모델·데이터 없이 돈다(가짜 라우터).

실행: python -m unittest tests.test_notice_qa_crag -v
"""
import asyncio
import importlib.util
import json
import re
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("openai", "langgraph", "yaml", "numpy"))


class FakeRouter:
    """route 역할의 구조화 출력만 흉내 낸다. label_fn(question, 후보 원문 목록) -> {id: label}. 설명(answer)은 실패시켜 추출형으로 내린다."""

    def __init__(self, label_fn=None, fail=False):
        self.label_fn, self.fail, self.calls = label_fn, fail, []

    async def generate(self, role, messages, schema=None):
        from agent.llm import LLMError
        from agent.llm.providers import Completion

        self.calls.append(role)
        if self.fail:
            raise LLMError("down")
        user = messages[-1]["content"]
        if schema is None:  # 질의 재작성
            return Completion(text="지원 금액", provider="fake")
        q = re.search(r"질문: (.*)\n", user).group(1)
        cands = json.loads(re.search(r"<sources>(.*)</sources>", user, re.S).group(1))
        labels = self.label_fn(q, cands)
        parsed = schema.model_validate({"items": [{"id": c["id"], "label": labels.get(c["id"], "irrelevant")} for c in cands]})
        return Completion(text="", provider="fake", parsed=parsed, usage={"prompt_tokens": 10, "completion_tokens": 2})

    async def open_stream(self, role, messages):
        from agent.llm import AllProvidersFailed

        raise AllProvidersFailed("answer")


def run(qa, question, notice_ids=None):
    from agent.agents.notice_qa import run_qa

    async def go():
        return [e async for e in run_qa(qa, {"question": question, "notice_ids": notice_ids})]

    return asyncio.run(go())


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestCragV2(unittest.TestCase):
    def build(self, router, crag="v2"):
        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        return build_notice_qa(retriever(), router, META.get, lambda: {"N1", "N2"}, crag=crag)

    def test_relevant_plus_ambiguous_context_and_refined(self):
        def labels(q, cands):
            return {c["id"]: ("relevant" if "자금" in c["원문"] else "ambiguous" if "신청" in c["원문"] else "irrelevant") for c in cands}

        ev = run(self.build(FakeRouter(labels)), "지원 자금은 얼마인가요?")
        grade = next(e for e in ev if e["type"] == "grade")
        self.assertIn("relevant", {x["label"] for x in grade["labels"]})
        done = ev[-1]
        self.assertIn("N1", done["notice_ids"])  # 관련(자금) + 모호(신청 방법) 둘 다 근거
        self.assertIn("grade_evidence_llm", done["tools_used"])
        self.assertIn("refine_knowledge", done["tools_used"])
        self.assertNotIn("abstain", done["tools_used"])
        self.assertNotIn("abstain_guide", done["tools_used"])  # 근거가 있으면 안내 문구 없이 답한다
        self.assertTrue(done["context"])                         # 답변에 넘긴 근거 청크(평가용)
        self.assertTrue(any(c.startswith("N1#support_details") for c in done["context"]))  # 관련(자금) 청크가 근거에 있다
        text = " ".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("확인되지 않았습니다", text)

    def test_answer_with_evidence_has_no_guide_even_for_document_question(self):
        ev = run(self.build(FakeRouter(lambda q, cands: {c["id"]: "relevant" for c in cands if "서류" in c["원문"]})),
                 "제출 서류 뭐 내야 돼?", notice_ids=["N2"])  # N2에 제출 서류 문장이 있다
        done = ev[-1]
        self.assertNotEqual(done["reason_code"], "NO_EVIDENCE")
        self.assertNotIn("abstain_guide", done["tools_used"])

    def test_no_relevant_rewrites_then_abstains_with_links(self):
        r = FakeRouter(lambda q, cands: {c["id"]: "ambiguous" for c in cands})  # 모호뿐이면 답하지 않는다
        ev = run(self.build(r), "드론 자격증 학원비 지원")
        done = ev[-1]
        self.assertEqual((done["outcome"], done["reason_code"]), ("held", "NO_EVIDENCE"))
        self.assertIn("rewrite_query", done["tools_used"])
        self.assertEqual(r.calls.count("route"), 3)  # 판정 2회 + 재작성 1회
        text = " ".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("https://example.org/", text)  # 가까웠던 공고 원문 링크 안내

    def test_model_failure_falls_back_to_rule_grade(self):
        ev = run(self.build(FakeRouter(fail=True)), "신청 방법 온라인 접수", notice_ids=["N1"])
        done = ev[-1]
        self.assertFalse(any(e["type"] == "grade" for e in ev))
        self.assertIn("grade_evidence", done["tools_used"])  # 규칙 grade
        self.assertNotEqual(done["reason_code"], "NO_EVIDENCE")

    def test_invalid_candidate_ids_use_explicit_rule_fallback(self):
        class BrokenGradeRouter(FakeRouter):
            async def generate(self, role, messages, schema=None):
                result = await super().generate(role, messages, schema)
                if schema is not None:
                    items = result.parsed.items
                    if self.mode == "missing":
                        result.parsed.items = items[:-1]
                    elif self.mode == "duplicate":
                        result.parsed.items = [*items, items[0]]
                    else:
                        result.parsed.items = [*items[:-1], items[-1].model_copy(update={"id": "unknown"})]
                return result

        for mode in ("missing", "duplicate", "unknown"):
            with self.subTest(mode=mode):
                router = BrokenGradeRouter(lambda q, c: {x["id"]: "relevant" for x in c})
                router.mode = mode
                events = run(self.build(router), "지원 자금은 얼마인가요?")
                self.assertFalse(any(e["type"] == "grade" for e in events))
                self.assertIn("grade_evidence", events[-1]["tools_used"])

    def test_grade_votes_combine_and_two_calls(self):
        from agent.agents import notice_qa as nq

        ids = ["c0", "c1", "c2", "c3"]
        got = nq.combine_votes([{"c0": "relevant", "c1": "relevant", "c2": "relevant", "c3": "ambiguous"},
                                {"c0": "relevant", "c1": "ambiguous", "c2": "irrelevant"}], ids)
        self.assertEqual(got, {"c0": "relevant", "c1": "relevant", "c2": "ambiguous", "c3": "ambiguous"})  # c3: 모호+빠짐(무관)
        old = nq.GRADE_VOTES
        nq.GRADE_VOTES = 2
        try:
            r = FakeRouter(lambda q, cands: {c["id"]: "relevant" for c in cands if "자금" in c["원문"]})
            done = run(self.build(r), "지원 자금은 얼마인가요?")[-1]
            self.assertEqual(r.calls.count("route"), 2)  # 판정을 두 번 받는다(재작성 없음)
            self.assertNotEqual(done["reason_code"], "NO_EVIDENCE")
        finally:
            nq.GRADE_VOTES = old

    def test_v1_default_unchanged_and_bad_mode(self):
        import os

        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        os.environ.pop("NOTICE_QA_CRAG", None)
        qa = build_notice_qa(retriever(), FakeRouter(lambda q, c: {}), META.get, lambda: {"N1", "N2"})
        ev = run(qa, "신청 방법 온라인 접수", notice_ids=["N1"])
        self.assertFalse(any(e["type"] == "grade" for e in ev))  # v1은 모델 판정을 하지 않는다
        with self.assertRaises(ValueError):
            build_notice_qa(retriever(), None, META.get, lambda: set(), crag="v3")

    def test_abstain_guide_for_named_kstartup_notice(self):
        r = FakeRouter(lambda q, cands: {})  # 모두 무관 → 재작성 뒤 거절
        ev = run(self.build(r), "제출 서류 뭐 내야 돼?", notice_ids=["N1"])
        done = ev[-1]
        self.assertEqual(done["reason_code"], "NO_EVIDENCE")
        self.assertIn("abstain_guide", done["tools_used"])
        text = " ".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("K-Startup 공고는 제출서류", text)
        self.assertIn("https://example.org/1", text)      # 지목한 공고 링크만
        self.assertNotIn("https://example.org/2", text)
        self.assertIn("한번 확인해 보세요", text)          # '없다'로 끝내지 않고 링크로 안내
        self.assertNotIn("찾지 못했습니다", text)

    def test_abstain_guide_rules(self):
        from agent.agents.notice_qa import abstain_guide, abstain_topic

        self.assertEqual(abstain_topic("신청서 양식 어디서 받아?"), "documents")
        self.assertEqual(abstain_topic("지원금 최대 얼마야?"), "cost")
        self.assertEqual(abstain_topic("참가비는 무료야?"), "cost")
        self.assertEqual(abstain_topic("몇 개 기업이나 뽑아?"), "evaluation")
        self.assertEqual(abstain_topic("세금 체납 중이면 신청 못 해?"), "eligibility")
        self.assertEqual(abstain_topic("한 기업이 몇 번까지 상담받을 수 있어?"), "scale")
        self.assertEqual(abstain_topic("발표는 언제 나?"), "schedule")
        self.assertIsNone(abstain_topic("드론 자격증 학원비 지원"))
        self.assertIn("첨부 공고문", abstain_guide("제출 서류 알려줘", ["BIZINFO"]))
        self.assertIn("K-Startup", abstain_guide("제출 서류 알려줘", ["KSTARTUP"]))
        self.assertIn("첨부 공고문", abstain_guide("자부담 비율은?", ["KSTARTUP"]))  # 출처별 문구가 없으면 공통 문구
        self.assertIsNone(abstain_guide("이 사업 좋아?", ["KSTARTUP"]))

    def test_refine_strips(self):
        from agent.agents.notice_qa import refine_strips

        text = "사업 개요. 지원 금액은 최대 1억 원이다. 신청은 온라인으로 한다."
        self.assertIn("1억", refine_strips("지원 금액 얼마", text))
        self.assertNotIn("온라인", refine_strips("지원 금액 얼마", text))
        self.assertTrue(refine_strips("전혀 다른 말", text))  # 겹치는 문장이 없으면 앞 문장


class TestEvalCragScore(unittest.TestCase):
    def test_prf_and_score(self):
        from tools.eval_crag import prf, score

        self.assertEqual(prf(0, 0, 0)["f1"], 0.0)
        qrels = {"Q1": {"A": 2, "B": 0, "C": 1}, "N1": {"D": 0}}
        rows = [
            {"qid": "Q1", "kind": "normal", "retrieved": ["A", "B", "C", "X"], "kept": ["A", "B"], "reason_code": None},
            {"qid": "N1", "kind": "negative", "retrieved": ["D"], "kept": [], "reason_code": "NO_EVIDENCE"},
        ]
        m = score(rows, qrels)
        self.assertEqual((m["evidence"]["tp"], m["evidence"]["fp"], m["evidence"]["fn"]), (1, 1, 1))  # A 맞음, B 틀림, C 놓침
        self.assertEqual(m["evidence_strict"]["tp"], 1)
        self.assertEqual(m["unjudged_candidates"], 1)  # X는 판정 없음
        self.assertEqual(m["abstain"]["f1"], 1.0)

    def test_aggregate_repeats(self):
        from tools.eval_crag import aggregate

        def res(f1, codes):
            m = {"f1": f1, "precision": f1, "recall": f1}
            return {"metrics": {"evidence": m, "evidence_strict": m, "abstain": m},
                    "rows": [{"qid": q, "reason_code": c, "kept": []} for q, c in codes]}
        a = aggregate([res(0.8, [("Q1", None), ("N1", "NO_EVIDENCE")]), res(0.6, [("Q1", "NO_EVIDENCE"), ("N1", "NO_EVIDENCE")])])
        self.assertEqual(a["mean"]["abstain"]["f1"], 0.7)
        self.assertEqual(a["sd"]["abstain"]["f1"], 0.1)
        self.assertEqual((a["stability"]["abstain_flip_share"], a["stability"]["abstain_flip_qids"]), (0.5, ["Q1"]))

    def test_answer_score_counts_citations_and_numbers(self):
        from tools.eval_crag import answer_score

        chunks = {"A#elig:0": "지원 대상: 창업 7년 이내, 대표자 만 39세 이하. 지원금 최대 1억 원", "B#elig:0": "다른 공고"}
        qrels = {"Q1": {"A": 2, "B": 0}}
        rows = [
            {"qid": "Q1", "kind": "normal", "outcome": "answered", "cited": ["A#elig:0"],
             "answer": "네, 창업 7년 이내 기업이 대상입니다 [A#elig:0]. 지원금은 최대 2억 원입니다 [A#elig:0]. 꼭 확인해 보세요 [B#elig:0]. 확실히 됩니다."},
            {"qid": "N1", "kind": "negative", "outcome": "answered", "cited": [], "answer": "해당 공고가 없습니다."},
            {"qid": "Q2", "kind": "normal", "outcome": "held", "reason_code": "NO_EVIDENCE", "answer": ""},
        ]
        m = answer_score(rows, qrels, chunks)
        self.assertEqual((m["answered_share"], m["held_share"], m["negative_answered"]), (0.6667, 0.3333, 1))
        self.assertEqual((m["citation_judged"], m["citation_relevant_share"]), (2, 0.5))  # A 관련, B 무관
        self.assertEqual((m["numeric_claims"], m["numeric_supported_share"]), (2, 0.5))  # 7년은 원문에 있고 2억 원은 없다
        self.assertEqual(m["sentences"], 5)
        self.assertEqual(m["cited_sentence_share"], 0.6)
        self.assertEqual(m["guarantee_phrases"], 1)
        spaced = [{**rows[0], "answer": "네, 창업 7년 이내 기업이 대상입니다. [A#elig:0] 자세한 내용은 공고 원문에서 확인해 주세요."}]
        self.assertEqual(answer_score(spaced, qrels, chunks)["cited_sentence_share"], 1.0)  # 띄어 쓴 [id]도 앞 문장의 인용

    def test_multi_citation_stays_with_its_sentence(self):
        """notice-qa-v0.3은 근거가 둘이면 [id1][id2]로 잇게 한다. 서비스 문장 끊기와 평가가 둘 다 앞 문장에 붙여야 한다."""
        from agent.guards import CITATION, split_sentences
        from tools.eval_crag import answer_sentences

        text = "아니요, 지원 대상은 시흥시 소재 기업입니다. [A#elig:0][A#elig:1] 지원금은 최대 1억 원입니다.[A#amt:0] 자세한 내용은 공고 원문에서 확인해 주세요."
        sents = answer_sentences(text)
        self.assertEqual(len(sents), 3)
        self.assertEqual(CITATION.findall(sents[0]), ["A#elig:0", "A#elig:1"])
        self.assertEqual(CITATION.findall(sents[1]), ["A#amt:0"])
        done, rest = split_sentences(text)
        self.assertEqual(done[0], sents[0])
        titled = "해외 전시회 지원으로는 「[부산] 2026년 해외전시회 참가 지원」이 있습니다. [B#elig:0] 다음 문장"
        done, rest = split_sentences(titled)  # 공고명 속 [부산] 뒤에서 끊지 않는다
        self.assertEqual(done, ["해외 전시회 지원으로는 「[부산] 2026년 해외전시회 참가 지원」이 있습니다. [B#elig:0]"])
        self.assertEqual(rest, "다음 문장")

    def test_dates_do_not_split_sentences(self):
        """2026-12-14: '2020. 12. 31.'·'2020.12.31.' 날짜에서 문장이 잘렸다. 숫자 바로 뒤 마침표에서는 끊지 않는다."""
        from agent.guards import split_sentences

        done, rest = split_sentences("지원은 2020. 12. 31. 이전 설비가 대상입니다.[A#x:1] 기간은 2026.12.14.까지입니다. 다음")
        self.assertEqual(done, ["지원은 2020. 12. 31. 이전 설비가 대상입니다.[A#x:1]", "기간은 2026.12.14.까지입니다."])
        self.assertEqual(rest, "다음")

    def test_citation_after_streamed_newline_stays_with_its_sentence(self):
        """2026-12-24: 줄바꿈 조각이 근거 표시보다 먼저 도착하면 문장이 거기서 끊겨 근거만 남은 문장이 생겼다."""
        from agent.guards import split_sentences

        def stream(pieces, **kw):
            buf, out = "", []
            for p in pieces:
                done, buf = split_sentences(buf + p, **kw)
                out += done
            return [*out, buf]

        self.assertEqual(stream(["대상입니다.", "\n", "[A#x:0]", "[A#x:1]", "\n\n", "확인하세요."]),
                         ["대상입니다.\n[A#x:0][A#x:1]", "확인하세요."])
        self.assertEqual(stream(["대상입니다.", "\n\n", "[1]", "[2]", "\n\n", "확인하세요."], numbered=True),
                         ["대상입니다.\n\n[1][2]", "확인하세요."])
        self.assertEqual(stream(["첫째입니다. ", "[0] ", "둘째입니다. ", "[1] ", "셋째"], numbered=True),
                         ["첫째입니다. [0]", "둘째입니다. [1]", "셋째"])
        self.assertEqual(stream(["네, 대상입니다.", "\n\n", "[부산]", " 공고의 대상은 부산 기업입니다.[A#x:0]"]),
                         ["네, 대상입니다.", "[부산] 공고의 대상은 부산 기업입니다.[A#x:0]"])
        self.assertEqual(stream(["사업은 「[부산] ", "전시회」입니다. ", "다음"], numbered=True),
                         ["사업은 「[부산] 전시회」입니다.", "다음"])

    def test_spaced_citation_is_normalized(self):
        """운영(2026-12-02)에서 모델이 [ id ]처럼 빈칸을 넣어 인용이 날 글자로 보였다. 가드 전에 빈칸을 지운다."""
        from agent.guards import CITATION, normalize_citations, sentence_guard, split_sentences

        text = "진주시 소재 제조업체가 대상입니다[ BIZINFO:P1#eligibility_api:0]. 확인하세요 [ A#x:1 ] 끝"
        fixed = normalize_citations(text)
        self.assertEqual(CITATION.findall(fixed), ["BIZINFO:P1#eligibility_api:0", "A#x:1"])
        self.assertEqual(normalize_citations("「[부산] 공고」"), "「[부산] 공고」")  # 공고명 대괄호는 그대로
        self.assertEqual(sentence_guard(normalize_citations("대상입니다 [ Z#y:0 ]"), {"A#x:1"}, False), "citation")  # 지어낸 근거는 여전히 막는다
        done, rest = split_sentences("대상입니다. [ A#x:1 ] 다음 문장")
        self.assertEqual(done, ["대상입니다. [ A#x:1 ]"])

    def test_json_citation_is_normalized(self):
        """9B가 근거를 JSON 꼴로 달면(2026-12-17 Q061) [id][id]로 바꾼다. #이 없는 값·공고명 대괄호는 그대로."""
        from agent.guards import CITATION, normalize_citations

        text = '지원합니다 [{"id": "BIZINFO:P1#att_benefit@f0-744:0"}, {"id": "BIZINFO:P1#support_details:0"}].'
        fixed = normalize_citations(text)
        self.assertEqual(fixed, "지원합니다 [BIZINFO:P1#att_benefit@f0-744:0][BIZINFO:P1#support_details:0].")
        self.assertEqual(CITATION.findall(fixed), ["BIZINFO:P1#att_benefit@f0-744:0", "BIZINFO:P1#support_details:0"])
        self.assertEqual(normalize_citations('대상 [{"id": "A#x:0"}]'), "대상 [A#x:0]")
        self.assertEqual(normalize_citations("대상 [{'id': 'A#x:0'},{'id':'B#y:1'}]"), "대상 [A#x:0][B#y:1]")
        self.assertEqual(normalize_citations('대상 ["A#x:0", "B#y:1"]'), "대상 [A#x:0][B#y:1]")
        for t in ('[{"id": "noid"}]', '서류 ["사업계획서", "등록증"]', "「[부산] 공고」"):
            self.assertEqual(normalize_citations(t), t)

    def test_split_is_stratified_and_stable(self):
        from tools.eval_crag import make_split

        a, b = make_split(), make_split()
        self.assertEqual(a, b)
        self.assertFalse(set(a["dev"]) & set(a["test"]))
        self.assertTrue(any(q.startswith("N") for q in a["test"]) and any(q.startswith("N") for q in a["dev"]))


class TestEvalNoticeQaScore(unittest.TestCase):
    """골든셋 채점(tools/eval_notice_qa.py). 모델·데이터 없이 손으로 만든 행으로 계산을 확인한다."""

    @staticmethod
    def row(qid, kind, gold, ctx=(), retrieved=(), reason=None, outcome="answered", provider=None, text="", tools=(),
            question="지원 금액은?", stratum="KSTARTUP"):
        return {"qid": qid, "kind": kind, "chunk_ids": list(gold), "context": list(ctx), "retrieved": list(retrieved),
                "cited": [], "reason_code": reason, "outcome": outcome, "provider": provider, "text": text,
                "tools_used": list(tools), "question": question, "stratum": stratum}

    def test_score_counts(self):
        from tools.eval_notice_qa import score

        rows = [
            self.row("Q1", "answerable", ["a", "b"], ctx=["a", "x"], retrieved=["a", "b", "x"]),          # 적중, 재현 1/2, 정밀 1/2
            self.row("Q2", "answerable", ["c"], ctx=["y"], retrieved=["c", "y"]),                          # 빗나감(검색엔 있음)
            self.row("Q3", "answerable", ["d"], reason="NO_EVIDENCE", outcome="held"),                     # 잘못 거절
            self.row("N1", "unanswerable", [], reason="NO_EVIDENCE", outcome="held", text="… https://x",
                     tools=["abstain", "abstain_guide"]),                                                    # 올바른 거절 + 안내 + 링크
            self.row("N2", "unanswerable", [], ctx=["z"]),                                                 # 답 없는데 답함
        ]
        m = score(rows)
        a, u = m["answerable_metrics"], m["unanswerable_metrics"]
        self.assertEqual(a["context_hit"], round(1 / 3, 4))
        self.assertEqual(a["retrieval_hit"], round(2 / 3, 4))
        self.assertEqual(a["context_recall"], round((0.5 + 0 + 0) / 3, 4))
        self.assertEqual(a["context_precision"], round((0.5 + 0) / 2, 4))
        self.assertEqual(a["false_abstain"], round(1 / 3, 4))
        self.assertEqual((u["abstain_rate"], u["with_guide"], u["with_link"]), (0.5, 1.0, 1.0))
        self.assertEqual((m["abstain"]["tp"], m["abstain"]["fp"], m["abstain"]["fn"]), (1, 1, 1))

    def test_style_only_counts_model_answers(self):
        from tools.eval_notice_qa import CONCLUSION_FIRST, is_yes_no, score

        self.assertTrue(is_yes_no("벤처투자회사도 여기 입점 신청할 수 있어?"))
        self.assertTrue(is_yes_no("시흥 말고 다른 지역 회사도 받을 수 있어?"))
        self.assertFalse(is_yes_no("지원 금액은 얼마야?"))
        self.assertFalse(is_yes_no("유럽 전시회 나가면 얼마까지 지원돼?"))   # 의문사가 있으면 예·아니요 질문이 아니다
        self.assertFalse(is_yes_no("이거 참여하면 뭘 지원받을 수 있어?"))
        self.assertTrue(CONCLUSION_FIRST.search("아니요, 지원 대상은 시흥시 소재 중소기업입니다."))
        self.assertTrue(CONCLUSION_FIRST.search("공고 내용만으로는 단정하기 어렵습니다. …"))
        self.assertFalse(CONCLUSION_FIRST.search("지원 대상은 시흥시 소재 중소기업이므로 받을 수 없습니다."))
        q = "다른 지역 회사도 받을 수 있어?"
        rows = [self.row("Q1", "answerable", ["a"], ctx=["a"], provider="gpt", text="아니요, 시흥시 소재여야 합니다.", question=q),
                self.row("Q2", "answerable", ["b"], ctx=["b"], provider="gpt", text="시흥시 소재여야 합니다.", question=q),
                self.row("Q3", "answerable", ["c"], ctx=["c"], provider=None, text="「공고」 …", question=q)]  # 템플릿 답은 뺀다
        st = score(rows)["style"]
        self.assertEqual((st["yes_no_answered_by_model"], st["conclusion_first"]), (2, 0.5))


class TestRagasSummary(unittest.TestCase):
    def test_clean_and_summarize(self):
        from tools.eval_ragas import clean_answer, summarize

        self.assertEqual(clean_answer("네, 대상입니다.[N1#a:0] 자세한 내용은 공고 원문에서 확인해 주세요."), "네, 대상입니다.")
        rows = [{"kind": "answerable", "reason_code": None, "provider": "gpt"}, {"kind": "answerable", "reason_code": "NO_EVIDENCE"},
                {"kind": "unanswerable", "reason_code": "NO_EVIDENCE"}]
        judged = [{"qid": "Q1", "faithfulness": 0.5, "relevancy": 1.0, "correctness": 1.0, "correctness_label": "correct"}]
        s = summarize(rows, judged)
        self.assertEqual((s["faithfulness"], s["answer_correctness"], s["answer_correctness_all"]), (0.5, 1.0, 0.5))
        self.assertEqual(s["not_judged_abstained"], 1)


if __name__ == "__main__":
    unittest.main()
