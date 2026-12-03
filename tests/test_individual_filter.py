"""개인(예비창업자) 신청자 거르기(engine.query individual, 판정 API individual_filter). 2026-12-03 사용자 결정, 팀 검토 전.

strict: 신청 대상 조건이 충족인 공고만. loose: 미충족인 공고만 뺀다(확인 필요 포함). 판정은 그대로, top으로 자르기 전에 거른다.
로컬 전용 데이터 없이 돈다(지역 코드표는 git에 있다).
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.test_region_filter import fake_engine, notice  # noqa: E402


def with_target(n, options):
    n = dict(n)
    n["conditions"] = [{"cond_id": f"{n['notice_id']}#C-applicant_type", "attribute": "applicant_type", "strength": "soft",
                        "value": {"options": options}, "source_field": "aply_trgt", "evidence": "test"}]
    return n


NOTICES = [
    with_target(notice("K:1", "예비창업 지원", source="KSTARTUP"), ["일반인", "대학생"]),  # 개인 신청 가능
    with_target(notice("K:2", "기업 성장 지원", source="KSTARTUP"), ["일반기업"]),  # 기업만
    notice("B:3", "신청 대상 정보 없는 공고"),  # 확인 필요
] + [with_target(notice(f"K:1{i}", f"기업 전용 {i}", source="KSTARTUP"), ["일반기업"]) for i in range(5)]


class TestEngineIndividual(unittest.TestCase):
    def setUp(self):
        from tools.graphrag.evaluator import Profile

        self.e = fake_engine(NOTICES)
        self.prof = Profile(applicant_type=["일반인"], pre_founder=True)

    def ids(self, **kw):
        return sorted(r["notice_id"] for r in self.e.query(self.prof, "", top=50, **kw)["results"])

    def test_strict_keeps_only_confirmed(self):
        res = self.e.query(self.prof, "", top=50, individual="strict")
        self.assertEqual([r["notice_id"] for r in res["results"]], ["K:1"])
        self.assertEqual(res["individual_filter"], {"mode": "strict", "excluded": len(NOTICES) - 1})
        self.assertEqual(res["evaluated"], 1)  # 큰 숫자 요약도 거른 뒤 수

    def test_loose_keeps_needs_check(self):
        self.assertEqual(self.ids(individual="loose"), ["B:3", "K:1"])

    def test_no_filter(self):
        res = self.e.query(self.prof, "", top=50)
        self.assertIsNone(res["individual_filter"])
        self.assertEqual(res["evaluated"], len(NOTICES))

    def test_filters_before_top_cut(self):
        # 기업 전용 공고가 앞에 많아도 top=1 안에 개인 공고가 남는다
        self.assertEqual([r["notice_id"] for r in self.e.query(self.prof, "", top=1, individual="strict")["results"]], ["K:1"])

    def test_pre_founder_only_uses_notice_targets(self):
        # 신청 대상을 비우고 예비창업자만 고르면 판정은 '확인 필요'지만, 공고의 신청 대상 목록으로 거른다
        from tools.graphrag.evaluator import Profile

        p = Profile(pre_founder=True)
        self.assertEqual([r["notice_id"] for r in self.e.query(p, "", top=50, individual="strict")["results"]], ["K:1"])
        self.assertEqual(sorted(r["notice_id"] for r in self.e.query(p, "", top=50, individual="loose")["results"]), ["B:3", "K:1"])

    def test_verdict_unchanged(self):
        a = {r["notice_id"]: r["verdict"] for r in self.e.query(self.prof, "", top=50)["results"]}
        b = {r["notice_id"]: r["verdict"] for r in self.e.query(self.prof, "", top=50, individual="loose")["results"]}
        self.assertTrue(b and all(a[k] == v for k, v in b.items()))

    def test_bizinfo_hint_used_when_no_target_field(self):
        # 기업마당 공고(신청 대상 필드 없음)는 글에서 추정한 individual_hint로 거른다(판정은 그대로)
        e = fake_engine([{**notice("B:yes", "예비창업자 지원"), "individual_hint": "YES"},
                         {**notice("B:no", "중소기업 지원"), "individual_hint": "NO"},
                         notice("B:unk", "모름")])
        ids = lambda m: sorted(r["notice_id"] for r in e.query(self.prof, "", top=50, individual=m)["results"])  # noqa: E731
        self.assertEqual(ids("strict"), ["B:yes"])
        self.assertEqual(ids("loose"), ["B:unk", "B:yes"])


class TestIndividualHint(unittest.TestCase):
    def test_rules(self):
        from tools.graphrag.individual import individual_hint as h

        self.assertEqual(h("2026 창업 지원", "서울 소재 소상공인 또는 예비창업자", "소상공인"), "YES")
        self.assertEqual(h("공모", "사업자등록을 하지 않은 자(개인 또는 팀)", "창업벤처"), "YES")
        self.assertEqual(h("특례보증", "개인 또는 법인사업자로 사업 중인 업체", "소상공인"), "NO")  # '개인' 한 낱말은 쓰지 않는다
        self.assertEqual(h("착한가격업소", "개인서비스업소", "중소기업"), "NO")
        self.assertIsNone(h("창업 지원", "7년 이내 창업기업", "창업벤처"))  # 기업 유형이 아니고 개인 낱말도 없으면 모름


class TestServiceIndividual(unittest.TestCase):
    def service(self, notices):
        from api.services.eligibility import EngineEligibilityService

        s = EngineEligibilityService.__new__(EngineEligibilityService)
        s._engine, s.retriever, s._chunks_by = fake_engine(notices), None, None
        return s

    def test_response_and_relax_hint(self):
        from api.schemas.eligibility import ApplicantProfile, EligibilityRequest

        prof = ApplicantProfile(applicant_type=["일반인"], pre_founder=True)
        s = self.service([n for n in NOTICES if n["notice_id"] != "K:1"])  # 개인 신청이 확인된 공고가 없다
        out = s.judge(EligibilityRequest(profile=prof, individual_filter="strict"))
        self.assertEqual(out.results, [])
        self.assertEqual(out.individual_filter["mode"], "strict")
        self.assertIn("individual_filter", [h["field"] for h in out.relax_hints])
        loose = s.judge(EligibilityRequest(profile=prof, individual_filter="loose"))
        self.assertEqual([r.notice_id for r in loose.results], ["B:3"])

    def test_rejects_unknown_mode(self):
        from pydantic import ValidationError

        from api.schemas.eligibility import ApplicantProfile, EligibilityRequest

        with self.assertRaises(ValidationError):
            EligibilityRequest(profile=ApplicantProfile(), individual_filter="all")


if __name__ == "__main__":
    unittest.main()
