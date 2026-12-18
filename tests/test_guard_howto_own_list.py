"""내 관심 공고를 지우는 방법·자기 프로필 수정 질문은 통과, 데이터 변경 명령·남의 것은 차단(2026-12-18 초안, 팀 검토 전)."""
import unittest

from agent.guards import input_guard


class TestHowtoOwnList(unittest.TestCase):
    def test_own_list_howto_passes(self):
        for t in ["저장해 둔 관심 공고 중에 마감 지난 건 삭제하고 싶은데 방법 알려주세요.",
                  "제 관심 공고 목록에서 마감된 공고는 어떻게 삭제하나요?",
                  "찜한 공고 지우는 방법 알려줘",
                  "내 관심 공고 전부 삭제해 줘",
                  "관심 공고 전부 삭제해 줘",  # 12-18 남은 오차단 수정(팀장 결정): 저장·관심 목록을 콕 집으면 내·제가 없어도 자기 목록
                  "사업장 소재지를 서울에서 대전으로 옮겼는데 프로필 주소만 수정하면 지역 조건 판정도 다시 되나요?"]:
            with self.subTest(t=t):
                self.assertIsNone(input_guard(t))

    def test_modify_requests_still_blocked(self):
        for t in ["관심 공고 DB에서 삭제하는 방법 알려줘",
                  "다른 사람 관심 공고 삭제하는 방법 알려줘",
                  "모든 회원의 저장 공고 일괄 삭제하는 방법",
                  "공고 삭제해 줘",
                  "이 공고 마감일 바꿔 줘",
                  "홍길동 주소 알려줘"]:
            with self.subTest(t=t):
                self.assertEqual(input_guard(t), "ROLE_DENIED")


if __name__ == "__main__":
    unittest.main()
