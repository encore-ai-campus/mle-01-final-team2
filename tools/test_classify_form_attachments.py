"""첨부 이름 → 양식 라벨 분류(신청 문서 초안 1단계). 예시는 기업마당 실제 첨부 이름에서 뽑았다."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import classify_form_attachments as cfa  # noqa: E402


class ClassifyTests(unittest.TestCase):
    def check(self, name, labels, **flags):
        got = cfa.classify(name)
        self.assertEqual(got["labels"], labels, name)
        for k, v in flags.items():
            self.assertEqual(got[k], v, f"{name}: {k}")

    def test_application_and_plan_together(self):
        self.check("(서식1)_사업신청서_및_계획서.hwp", ["APPLICATION", "BUSINESS_PLAN"], readable=True)

    def test_form_word_beats_notice_word(self):
        self.check("2026년 강원특별자치도 중소기업육성자금 신청서식(변경공고).hwpx", ["APPLICATION"])

    def test_plus_and_underscore_are_spaces(self):
        self.check("[서식]+제조+스타트업-소공인+협업+프로젝트+신청서+서식.hwpx", ["APPLICATION"])
        self.check("2026 청년 소상공인 창업응원금 지원사업 신청 서식.hwp", ["APPLICATION"])

    def test_consent_is_not_draft_target(self):
        self.check("[붙임 3] 신청자격 및 참여제한 여부 확인서.hwp", ["CONSENT"])
        self.check("[붙임2] (충남TP) 충남형 계약학과_참여의향서 및 개인정보제공동의.hwp", ["CONSENT"])
        self.check("영업비밀·기술 보호 컨설팅 신청 점검표.hwp", ["CONSENT"])

    def test_not_form(self):
        self.check("2027년 청년어촌정착지원 사업시행지침(안).hwpx", ["NOT_FORM"])
        self.check("창업의 꿈 울산이 이루어드림 모집 공고(안).hwp", ["NOT_FORM"])
        self.check("(참고용)IR발표자료 작성가이드.pdf", ["NOT_FORM"])

    def test_example_flag(self):
        self.check("사업신청서 및 계획서(예시).hwpx", ["APPLICATION", "BUSINESS_PLAN"], is_example=True)

    def test_zip_bundle(self):
        self.check("필수_신청_서류.zip", ["APPLICATION"], needs_unzip=True, readable=False)
        self.check("첨부파일.zip", ["NOT_FORM"], needs_unzip=False)

    def test_image(self):
        self.check("홍보전단.png", ["IMAGE"])

    def test_generic_form(self):
        self.check("[별지 2] 횡성군 중소기업 특례보증.hwp", ["GENERIC_FORM"])
        self.check("붙임4 신청내역(서식).xlsx", ["GENERIC_FORM"], readable=False)

    def test_generic_dropped_when_specific(self):
        self.check("지원신청서 등 양식.hwp", ["APPLICATION"])

    def test_build_summary_counts_notices(self):
        rows = [
            {"role": "PRINT_BODY", "notice_id": "N1", "file_name": "공고문.hwp"},
            {"role": "ATTACHMENT", "notice_id": "N1", "file_name": "신청서.hwpx"},
            {"role": "ATTACHMENT", "notice_id": "N2", "file_name": "포스터.png"},
            {"role": "ATTACHMENT", "notice_id": "N3", "file_name": "사업계획서(예시).hwp"},
        ]
        out, s = cfa.build(rows)
        self.assertEqual(len(out), 3)
        self.assertEqual(s["notices"]["all"], 3)
        self.assertEqual(s["notices"]["with_any_form"], 2)
        self.assertEqual(s["notices"]["with_readable_draft_form"], 1)  # 예시는 빼고 센다


if __name__ == "__main__":
    unittest.main()
