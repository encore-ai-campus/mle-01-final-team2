"""검색 평가셋 v1 계산과 판정 안전장치(지문·세부 사업별 상이) 시험. 네트워크 없이 돈다.

실행: python -m unittest tools.test_retrieval_eval_and_guards -v
"""
import dataclasses
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import retrieval_eval as rv  # noqa: E402
from graphrag import gold_bridge  # noqa: E402
from graphrag.evaluator import DEFAULT_OPTIONS, NEEDS_CHECK, NOT_ELIGIBLE, Profile, evaluate_notice, parse_business_age_options  # noqa: E402
from graphrag.regions import RegionGraph  # noqa: E402
from graphrag.text_guard import fingerprint, varies_hit  # noqa: E402

RG = RegionGraph()


class MetricTests(unittest.TestCase):
    def test_unjudged_are_dropped_not_zero(self):
        qrel = {"a": 2, "b": 0, "c": 1, "d": None}
        m = rv.metrics(["x", "a", "d", "b", "c"], qrel)  # x는 판정 없음, d는 판정 불가
        self.assertEqual(m["unjudged@10"], 2 / 5)
        self.assertEqual(m["p@5"], 2 / 5)  # 남은 a,b,c 중 관련 a,c
        self.assertEqual(m["recall@5"], 1.0)
        self.assertEqual(m["recall@5_strict"], 1.0)
        self.assertLess(m["ndcg@10"], 1.0)
        self.assertEqual(rv.metrics(["a", "c", "b"], qrel)["ndcg@10"], 1.0)

    def test_kappa_and_merge(self):
        self.assertEqual(rv.kappa([0, 1, 2], [0, 1, 2]), 1.0)
        log = [{"rows": [{"qid": "Q", "notice_id": "n1", "pass": "A", "rel": 2, "reason": ""},
                         {"qid": "Q", "notice_id": "n2", "pass": "A", "rel": 1, "reason": ""}]},
               {"rows": [{"qid": "Q", "notice_id": "n1", "pass": "B", "rel": 2, "reason": ""},
                         {"qid": "Q", "notice_id": "n2", "pass": "B", "rel": 0, "reason": ""}]}]
        pairs = rv.merge_llm(log)
        self.assertEqual((pairs[("Q", "n1")]["llm"], pairs[("Q", "n2")]["llm"]), (2, None))
        rows, stats = rv.build_qrels(pairs, {("Q", "n2"): 1})
        got = {r["notice_id"]: (r["rel"], r["source"]) for r in rows}
        self.assertEqual(got, {"n1": (2, "llm_agree"), "n2": (1, "human")})
        self.assertEqual(stats["llm_ab_agreement"], 0.5)

    def test_parse_drops_invalid_and_unknown_ids(self):
        text = '{"judgments": [{"id": "c1", "rel": 2, "reason": "ok"}, {"id": "c2", "rel": 5}, {"id": "c9", "rel": 0}, {"id": "c3", "rel": null}]}'
        got = rv.parse_judgments(text, ["c1", "c2", "c3"])
        self.assertEqual(set(got), {"c1", "c3"})
        self.assertEqual(rv.parse_judgments("not json", ["c1"]), {})

    def test_neg_false_hit(self):
        r = rv.neg_false_hit([10.0] * 19 + [1.0], [0.5, 12.0])
        self.assertEqual((r["threshold"], r["neg_false_hit_rate"]), (10.0, 0.5))

    def test_notice_rank_dedups(self):
        hits = [(3.0, {"notice_id": "a"}), (2.0, {"notice_id": "a"}), (1.0, {"notice_id": "b"})]
        self.assertEqual(rv.notice_rank(hits, 5), [("a", 3.0), ("b", 1.0)])


def _kstartup_notice(**kw) -> dict:
    ba = parse_business_age_options("1년미만,2년미만")
    n = {"notice_id": "KSTARTUP:T1", "source": "KSTARTUP", "conditions": [
        {"cond_id": "KSTARTUP:T1#C-business_age", "attribute": "business_age", "strength": "hard", "value": ba,
         "source_field": "biz_enyy", "evidence": "biz_enyy=1년미만,2년미만"}], "text_requirements": "unparsed", "deadline": "2026-12-31"}
    return {**n, **kw}


class AugmentTests(unittest.TestCase):
    def test_augment_keeps_v1_and_adds_only_new_pairs(self):
        v1 = [{"qid": "Q1", "notice_id": "A", "rel": 2, "source": "human", "llm_a": 2, "llm_b": 2}]
        log = [{"rows": [{"qid": "Q1", "notice_id": "A", "pass": p, "rel": 0, "reason": ""} for p in "AB"]
                + [{"qid": "Q1", "notice_id": "B", "pass": "A", "rel": 1, "reason": ""}, {"qid": "Q1", "notice_id": "B", "pass": "B", "rel": 1, "reason": ""},
                   {"qid": "Q1", "notice_id": "C", "pass": "A", "rel": 2, "reason": ""}, {"qid": "Q1", "notice_id": "C", "pass": "B", "rel": 0, "reason": ""}]}]
        rows, stats = rv.augment_qrels(v1, log, {("Q1", "C"): 1})
        by = {r["notice_id"]: r for r in rows}
        self.assertEqual(by["A"]["rel"], 2)            # v1 값은 새 판정으로 바꾸지 않는다
        self.assertNotIn("added_in", by["A"])
        self.assertEqual((by["B"]["rel"], by["B"]["source"]), (1, "llm_agree"))
        self.assertEqual((by["C"]["rel"], by["C"]["source"]), (1, "human"))  # A/B가 갈려도 사람 값이 이긴다
        self.assertEqual((stats["pairs_v1"], stats["pairs_added"]), (1, 2))


class GuardTests(unittest.TestCase):
    def test_fingerprint_ignores_whitespace(self):
        self.assertEqual(fingerprint("만 39세 이하\n 창업자"), fingerprint("만39세이하 창업자"))
        self.assertNotEqual(fingerprint("만 39세 이하"), fingerprint("만 40세 이하"))
        self.assertIsNone(fingerprint("  "))

    def test_varies_markers(self):
        self.assertEqual(varies_hit("지역 특화 기업 등 (각 세부 사업별 상이)"), "세부 사업별 상이")
        self.assertEqual(varies_hit(None, "(R&D일반트랙) 창업 7년 이내"), "일반트랙")
        self.assertIsNone(varies_hit("창업 7년 이내 기업", "서울 소재"))

    def test_varies_turns_hard_fail_into_needs_check(self):
        prof = Profile(business_age_years=5.0, pre_founder=False)
        hard = dataclasses.replace(DEFAULT_OPTIONS, g1_kstartup_age_unreviewed="hard")  # F-1만 보려고 G-1(검수 전 업력 soft)은 끈다
        plain = evaluate_notice(_kstartup_notice(), prof, RG, hard)
        self.assertEqual(plain["verdict"], NOT_ELIGIBLE)
        varied = evaluate_notice(_kstartup_notice(scope_varies="트랙별 상이"), prof, RG, hard)
        self.assertEqual(varied["verdict"], NEEDS_CHECK)
        self.assertIn("SCOPE_VARIES", varied["reasons"])
        off = dataclasses.replace(hard, f1_scope_varies="off")
        self.assertEqual(evaluate_notice(_kstartup_notice(scope_varies="트랙별 상이"), prof, RG, off)["verdict"], NOT_ELIGIBLE)

    def test_stale_review_is_not_attached(self):
        g = {"requirements": [{"req_id": "x"}], "review": {"whole_notice_complete": True, "source_sha256": fingerprint("옛 자격 문구"),
                                                            "reviewed_at": "2026-11-26"}}
        same = _kstartup_notice(eligibility_sha256=fingerprint("옛 자격  문구"))
        changed = _kstartup_notice(eligibility_sha256=fingerprint("새 자격 문구"))
        unknown = _kstartup_notice()  # 지문이 없으면 비교하지 않는다
        self.assertEqual(gold_bridge.attach([same, changed, unknown], {"KSTARTUP:T1": g}), 2)
        self.assertEqual((same["text_requirements"], "review_stale" in same), ("reviewed", False))
        self.assertNotIn("gold_requirements", changed)
        self.assertIn("REVIEW_STALE", evaluate_notice(changed, Profile(), RG)["reasons"])
        gold_bridge.detach([changed])
        self.assertNotIn("review_stale", changed)

    def test_gold_source_matches_current_text(self):
        """지금 정답 30건은 모두 공고 자격 문구와 지문이 같다(검수 조건을 하나도 버리지 않는다)."""
        from graphrag import cleaned
        if not cleaned.available():
            self.skipTest("정제 데이터 없음")
        gold = gold_bridge.load()
        d = cleaned.CLEANED / (cleaned.CLEANED / "LATEST").read_text().strip()
        cur = {r["notice_id"]: fingerprint(r.get("eligibility_text")) for r in cleaned._jsonl(d / "notices.jsonl")}
        self.assertEqual(len(gold), 30)
        self.assertTrue(all(g["review"]["source_sha256"] == cur.get(nid) for nid, g in gold.items()))



class NoMatchTests(unittest.TestCase):
    def test_decide(self):
        from graphrag import no_match
        self.assertTrue(no_match.decide(0.2, 0.4))
        # 2026-12-21 ft-nat 재측정: 대화체 추천 질문(덮음 0.26, 벡터 0.53)은 막지 않고, 무관한 질문(벡터 0.33)은 거른다
        self.assertFalse(no_match.decide(0.2633, 0.5331))  # "수출 처음 하는 서울 스타트업이 신청할 만한 지원사업 추천해줘"
        self.assertTrue(no_match.decide(0.1573, 0.3268))   # "반려견 미용 자격증 무료 강좌"
        self.assertTrue(no_match.decide(0.2371, 0.4441))   # "개인 해외여행 항공권 할인"(부정 질의 중 벡터 최고)
        self.assertFalse(no_match.decide(0.2, 0.7))   # 벡터가 높으면 결과를 낸다
        self.assertFalse(no_match.decide(0.5, 0.5))   # 덮음이 높으면 결과를 낸다
        self.assertTrue(no_match.decide(0.3, None))   # BM25만
        self.assertFalse(no_match.decide(0.4, None))

    def test_coverage_and_engine_query(self):
        from graphrag import no_match
        from graphrag.search import BM25
        docs = [{"chunk_id": "c1", "notice_id": "n1", "text": "스마트공장 구축 지원 사업 공고"},
                {"chunk_id": "c2", "notice_id": "n2", "text": "수출 바우처 해외 마케팅"}]
        bm = BM25(docs)
        self.assertGreater(bm.coverage("스마트공장 구축 지원"), bm.coverage("고양이 분양 상담"))
        self.assertLessEqual(bm.coverage("스마트공장 구축 지원"), 1.0)
        self.assertEqual(bm.coverage("고양이"), 0.0)
        check = no_match.bm25_signals(bm)
        self.assertTrue(check("고양이 분양 상담")["no_match"])
        self.assertFalse(check("스마트공장 구축 지원")["no_match"])
        # 대화체 군말·지역명·끝 조사는 덮음에서 뺀다(2026-12-02). 내용 낱말이 없으면 막지 않는다
        self.assertFalse(check("서울에서 스마트공장 구축을 지원받을 수 있는 사업 알려줘")["no_match"])
        self.assertTrue(check("서울에서 고양이 분양 상담 알려줘")["no_match"])
        self.assertFalse(check("지원사업 알려줘")["no_match"])
        self.assertIsNone(check("지원사업 알려줘")["coverage"])

    def test_core_query(self):
        from graphrag.no_match import core_query
        self.assertEqual(core_query("서울에서 예비창업자가 신청할 수 있는 지원사업 알려줘"), "예비창업자 신청")
        self.assertEqual(core_query("경기도에서 수출 바우처 받을 수 있어?"), "수출 바우처")
        self.assertEqual(core_query("반려견 미용 자격증 무료 강좌"), "반려견 미용 자격증 무료 강좌")  # 낱말 질의는 그대로
        self.assertEqual(core_query("전문가 평가 지원"), "전문가 평가 지원")  # 짧은 낱말의 '가'는 조사로 보지 않는다
        self.assertEqual(core_query("지원사업 알려줘"), "")
        self.assertEqual(core_query("투자 유치 IR 데모데이 참가 기업 모집"), "투자 유치 IR 데모데이 참가 기업 모집")

    def test_nomatch_rates(self):
        rows = [{"kind": "normal", "no_match": False}, {"kind": "normal", "no_match": True},
                {"kind": "negative", "no_match": True}, {"kind": "negative", "no_match": False}]
        r = rv.nomatch_rates(rows)
        self.assertEqual((r["normal_blocked_rate"], r["negative_false_hit_rate"]), (0.5, 0.5))


if __name__ == "__main__":
    unittest.main()
