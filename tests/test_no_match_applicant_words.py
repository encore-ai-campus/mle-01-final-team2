"""자기 조건을 말로 쓴 질문이 '맞는 공고 없음'으로 끝나지 않게(2026-12-28)."""
import unittest

from tools.graphrag.no_match import bm25_signals, core_query, coverage, topic_words

APPLICANT_ONLY = [
    "서울 마포구 3년차 소상공인이 받을 수 있는 지원사업 찾아줘", "서울 마포구에 있는 3년 된 소상공인인데 받을 수 있는 지원사업 알려줘",
    "경기 수원 업력 3년 중소기업이 신청할 수 있는 공고 찾아줘", "마포구 지원사업", "부산 해운대구 예비창업자 지원사업 추천해줘",
    "전주에서 창업한 지 2년 된 스타트업이 받을 수 있는 지원사업 있어?", "강릉에서 운영하는 자영업자 지원사업 찾아줘",
]
TOPICS = {"마포구 소상공인 수출 지원사업": "수출", "3년차 중소기업 스마트공장 구축": "스마트공장 구축", "소상공인 전시 참가 지원사업": "전시 참가",
          "가구 제조 중소기업 지원사업": "가구 제조", "고양이 분양 입양 상담": "고양이 분양 입양 상담", "개인 이사 비용 지원": "개인 이사 비용 지원", "마포구 소상공인인데 로또 당첨 번호 알려줘": "로또 당첨 번호"}


class Fake:
    def __init__(self, cov):
        self.cov, self.asked = cov, []

    def coverage(self, q, allowed=None):
        self.asked.append(q)
        return self.cov(q)


class TestApplicantWords(unittest.TestCase):
    def test_applicant_description_is_not_a_topic(self):
        for q in APPLICANT_ONLY:
            self.assertEqual(topic_words(q), "", q)
            self.assertFalse(bm25_signals(Fake(lambda _: 0.0))(q)["no_match"], q)

    def test_real_topics_stay(self):
        for q, want in TOPICS.items():
            self.assertEqual(topic_words(q), want, q)

    def test_unrelated_topic_is_still_blocked(self):
        self.assertTrue(bm25_signals(Fake(lambda _: 0.1))("마포구 소상공인인데 로또 당첨 번호 알려줘")["no_match"])

    def test_never_blocks_more_than_before(self):
        """빼기 전 덮음보다 작아지지 않는다."""
        for q in TOPICS:
            for before, after in ((.8, .1), (.1, .8)):
                f = Fake(lambda x, q=q, b=before, a=after: b if x == core_query(q) else a)
                self.assertGreaterEqual(coverage(f, q), f.cov(core_query(q)), q)


if __name__ == "__main__":
    unittest.main()
