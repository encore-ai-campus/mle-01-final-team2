"""검수한 조건의 표기가 입력 선택지에 없으면 신청 불가가 아니라 확인 필요여야 한다(2026-12-23).

실행: python -m unittest tests.test_review_label_choices -v
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.graphrag import evaluator as E  # noqa: E402

COMPANY = E.Profile(applicant_type="일반기업", business_types=[], certifications=[])


def status(attr: str, labels: list[str], negate: bool = False, prof: E.Profile = COMPANY) -> str:
    value = {"options": labels} if attr == "applicant_type" else {"labels": labels}
    cond = {"cond_id": "GOLD:x", "notice_id": "N:1", "attribute": attr, "strength": "hard", "gold": True,
            "negate": negate, "evidence": labels[0], "value": value}
    return E.evaluate_gold_condition(cond, prof, None).status


class ReviewLabelChoicesTest(unittest.TestCase):
    def test_label_users_cannot_pick_is_unknown(self):
        for attr, labels in [("applicant_type", ["사업주"]), ("applicant_type", ["기업", "연구소"]),
                             ("applicant_type", ["예비창업자", "초기 창업자"]),
                             ("business_type", ["우선지원대상기업", "중견기업"]), ("business_type", ["도시형 소공인"]),
                             ("certification", ["사업자등록증"])]:
            with self.subTest(attr=attr, labels=labels):
                self.assertEqual(status(attr, labels), E.UNK)
                self.assertEqual(status(attr, labels, negate=True), E.UNK)  # 제외 조건도 '해당 없음'으로 넘기지 않는다

    def test_label_users_can_pick_still_fails(self):
        for attr, labels in [("applicant_type", ["대학생"]), ("applicant_type", ["예비창업자"]),
                             ("business_type", ["소상공인"]), ("business_type", ["중견기업", "협동조합"]),
                             ("certification", ["벤처기업"])]:
            with self.subTest(attr=attr, labels=labels):
                self.assertEqual(status(attr, labels), E.UNSAT)

    def test_match_is_still_satisfied(self):
        prof = E.Profile(applicant_type="일반기업", business_types=["소상공인"], certifications=["벤처기업"])
        self.assertEqual(status("applicant_type", ["일반기업", "사업주"], prof=prof), E.SAT)
        self.assertEqual(status("business_type", ["소상공인", "도시형 소공인"], prof=prof), E.SAT)
        self.assertEqual(status("certification", ["벤처기업", "사업자등록증"], prof=prof), E.SAT)

    def test_value_outside_the_form_is_compared_as_before(self):
        prof = E.Profile(applicant_type="법인기업", business_types=["기타"])
        self.assertEqual(status("applicant_type", ["개인사업자"], prof=prof), E.UNSAT)
        self.assertEqual(status("business_type", ["벤처기업"], prof=prof), E.UNSAT)

    def test_choices_match_the_web_form(self):
        text = (ROOT / "web" / "lib" / "profile.ts").read_text(encoding="utf-8")

        def web(name: str) -> set[str]:
            body = re.search(rf"export const {name} = \[(.*?)\]", text, re.DOTALL).group(1)
            return set(re.findall(r'"([^"]+)"', body))

        self.assertEqual(web("APPLICANT_TYPES"), E.APPLICANT_OPTIONS)
        self.assertEqual(web("BUSINESS_TYPES"), E.BUSINESS_TYPE_CHOICES)
        self.assertEqual(web("CERTIFICATIONS"), E.CERTIFICATION_CHOICES)


if __name__ == "__main__":
    unittest.main()
