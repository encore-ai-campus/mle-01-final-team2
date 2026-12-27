"""양식 마크다운(kordoc 결과 모양) → 채울 항목. 예시는 기업마당 실제 양식을 줄여 만들었다(파일·kordoc 없이)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import extract_form_fields as eff  # noqa: E402

APP_AND_PLAN = """〈서식 1〉

2026 용인시 중소기업 수출멘토링 지원사업 참가 신청서

|  |  |  |  | 접수번호 |
| --- | --- | --- | --- | --- |
| 기업명 |  |  | 대표자 |  |
| 종업원수 |  | 전년도 매출액 |  | 억원 |
| 지원분야 |  | □ 원포인트 방문 컨설팅 |  | □ 수출 심층 컨설팅 |
| 제출서류 |  | 1. 신청서 및 추진계획서 1부<br>2. 사업자등록증 1부 |  |  |
| 담<br>당<br>자 | 성 명 |  | 부서/직위 |  |
| 담<br>당<br>자 | 전 화 |  | E-mail |  |
| 위와 같이 참가를 희망합니다.<br>2026년 월 일<br>용인시장 귀하 |  |  |  |  |

< 서식 2 >

# 2026 용인시 중소기업 수출멘토링 지원사업 참가계획서

■ 판매제품 소개

| 기업명 |  |
| --- | --- |
| 제품특성 | ※ 대상제품 특성, 활용분야, 기술성 |

■ 수출 현황

| 수출 유무 | □ 현재 수출을 하고 있음 □ 현재 수출을 하고 있지 않음 |
| --- | --- |

〈서식 3〉개인정보의 수집·이용·제공에 대한 동의서

| 개인정보 수집 목적 |  |
| --- | --- |
"""

GRID = """## 사업계획서

### 2. 자금 조달계획

| 구 분 |  | 소요자금 | 신청금액 | 자기자금 |
| --- | --- | --- | --- | --- |
| 합계금액 |  |  |  |  |
| 시설자금 | 건축비 |  |  |  |
| 시설자금 | 기계구입비 |  |  |  |
| 운영자금 |  |  |  |  |
"""

PLAN_HEADINGS = """사업계획서

1. 문제인식(Problem)

※ 창업 아이템의 개발 동기와 목적을 기재

2. 실현가능성(Solution)

- 개발 방안과 차별성
"""


def labels(part):
    return [f["label"] for f in part["fields"]]


class ExtractTests(unittest.TestCase):
    def test_parts_and_doc_types(self):
        r = eff.extract_fields(APP_AND_PLAN)
        self.assertEqual([p["doc_type"] for p in r["parts"]], ["APPLICATION", "BUSINESS_PLAN", "CONSENT"])
        self.assertEqual(r["parts"][2]["fields"], [])  # 동의서는 뽑지 않는다

    def test_application_fields_in_order(self):
        app = eff.extract_fields(APP_AND_PLAN)["parts"][0]
        self.assertEqual(labels(app)[:4], ["기업명", "대표자", "종업원수", "전년도 매출액"])
        self.assertNotIn("접수번호", labels(app))
        by = {f["label"]: f for f in app["fields"]}
        self.assertEqual(by["전년도 매출액"].get("unit"), "억원")
        self.assertEqual(by["지원분야"]["kind"], "short")  # 바로 옆 칸이 비어 있으면 short
        self.assertEqual(by["성명"].get("group"), "담당자")  # 세로 글자 묶음 이름을 붙인다

    def test_unit_of_the_next_field_is_not_taken(self):
        """2026-12-28 운영 화면: '사업자등록번호 (명)', '희망 투자 단계 (백만원)'."""
        md = "| 사업자등록번호 |  | 임직원 수 | (명) |\n| --- | --- | --- | --- |\n| 희망 투자 단계 |  | 희망 유치 규모 | (백만원) |\n| 매출액 |  |  | 백만원 |"
        got = {f["label"]: f.get("unit") or "" for f in eff.extract_fields("참가 신청서\n\n" + md)["parts"][0]["fields"]}
        self.assertEqual(got, {"사업자등록번호": "", "임직원 수": "명", "희망 투자 단계": "", "희망 유치 규모": "백만원", "매출액": "백만원"})

    def test_required_docs_and_declaration_skipped(self):
        r = eff.extract_fields(APP_AND_PLAN)
        self.assertIn("사업자등록증 1부", r["required_docs"])
        self.assertFalse(any("귀하" in lb for lb in labels(r["parts"][0])))

    def test_plan_narrative_and_choice(self):
        plan = eff.extract_fields(APP_AND_PLAN)["parts"][1]
        by = {f["label"]: f for f in plan["fields"]}
        self.assertEqual(by["제품특성"]["kind"], "narrative")
        self.assertIn("활용분야", by["제품특성"]["hint"])
        self.assertEqual(by["수출 유무"]["kind"], "choice")
        self.assertEqual(by["수출 유무"]["options"], ["현재 수출을 하고 있음", "현재 수출을 하고 있지 않음"])
        self.assertEqual(by["제품특성"]["section"], "판매제품 소개")

    def test_grid_table(self):
        p = eff.extract_fields(GRID)["parts"][0]
        self.assertEqual(len(p["fields"]), 1)
        f = p["fields"][0]
        self.assertEqual(f["kind"], "table")
        self.assertEqual(f["columns"], ["구분", "소요자금", "신청금액", "자기자금"])
        self.assertIn("시설자금", f["rows"])

    def test_heading_with_guide_becomes_narrative(self):
        p = eff.extract_fields(PLAN_HEADINGS)["parts"][0]
        self.assertEqual(p["doc_type"], "BUSINESS_PLAN")
        self.assertEqual([(f["label"], f["kind"]) for f in p["fields"]],
                         [("1. 문제인식(Problem)", "narrative"), ("2. 실현가능성(Solution)", "narrative")])
        self.assertIn("개발 동기", p["fields"][0]["hint"])

    def test_merged_group_is_not_grid(self):
        md = ("| 신청인 | 기업명 |  | 사업자등록번호 | 주업종 |\n| --- | --- | --- | --- | --- |\n"
              "| 신청인 | 대표자 |  | 형태 [ ] 법인 [ ] 개인 |  |\n| 주생산품목 |  |  |  |  |\n| 사업개시일 |  |  |  |  |\n")
        got = labels(eff.extract_fields("청년기업 인증 신청서\n\n" + md)["parts"][0])
        self.assertEqual(got[:2], ["기업명", "대표자"])
        self.assertIn("사업개시일", got)

    def test_after_award_forms_are_other(self):
        self.assertEqual(eff.doc_type_of("「창업 및 경쟁력강화 사업자금」 변경승인 신청서"), "OTHER")
        self.assertEqual(eff.doc_type_of("지원사업 완료보고서"), "OTHER")
        self.assertEqual(eff.doc_type_of("참가 신청서"), "APPLICATION")
        self.assertEqual(eff.doc_type_of("개인정보 수집·이용 동의서"), "CONSENT")

    def test_squash_vertical_letters(self):
        self.assertEqual(eff.squash("소\n재\n지"), "소재지")
        self.assertEqual(eff.squash("대 표 자"), "대표자")
        self.assertEqual(eff.squash("사업자\n등록번호"), "사업자 등록번호")


if __name__ == "__main__":
    unittest.main()
