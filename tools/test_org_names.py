"""기관 이름 직함 떼기(ORG-1, tools/org_names.py) 시험. 네트워크 없이 돈다(LLM은 가짜 함수)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import org_names as O  # noqa: E402

REGIONS = {"서울특별시", "서대문구", "성북구", "북구", "광주광역시", "통영시", "부천시", "경상북도", "양평군", "가평군"}


def splitter(names=(), ask=None, table=None):
    return O.OrgTitleSplitter(names, REGIONS, table, ask)


class AdminHeadTests(unittest.TestCase):
    def test_admin_heads_keep_office_name(self):
        sp = splitter()
        self.assertEqual(sp.split("서울특별시 서대문구청장"), ("서울특별시 서대문구청", "구청장", "admin"))  # 구청장은 ○○구청(사용자 결정)
        self.assertEqual(sp.split("광주광역시북구청장"), ("광주광역시북구청", "구청장", "admin"))
        self.assertEqual(sp.split("통영시장"), ("통영시", "시장", "admin"))
        self.assertEqual(sp.split("서울특별시장"), ("서울특별시", "시장", "admin"))
        self.assertEqual(sp.split("양평군수"), ("양평군", "군수", "admin"))
        self.assertEqual(sp.split("경상북도지사"), ("경상북도", "도지사", "admin"))

    def test_branch_offices_and_places_are_not_titles(self):
        """나라장터 이름(따로 둔 시험)에서 찾은 잘못: '○○ 경상남도지사'는 도지사가 아니라 지사(지점), '공장'은 직함이 아니다."""
        sp = splitter(ask=lambda n: {"org": n[:-1], "title": "장"})  # LLM이 있어도 묻지 않아야 한다
        self.assertEqual(sp.split("대한적십자사 경상북도지사")[1], None)
        for n in ("주식회사 케이씨씨글라스 여주공장", "포천학생야영장", "안동축산물공판장"):
            self.assertEqual(sp.split(n), (n, None, "none"))

    def test_market_names_are_not_cut(self):
        sp = splitter()
        for n in ("가락시장", "통영중앙시장", "남대문시장"):  # 앞부분이 지역 이름으로 끝나지 않는다
            self.assertEqual(sp.split(n), (n, None, "unresolved"))


class KnownOrgTests(unittest.TestCase):
    def test_split_when_front_is_another_known_org(self):
        sp = splitter(["인천테크노파크", "중소벤처기업부", "창업진흥원", "(재)인천테크노파크원장", "중소벤처기업부 장관"])
        self.assertEqual(sp.split("(재)인천테크노파크원장"), ("(재)인천테크노파크", "원장", "known"))
        self.assertEqual(sp.split("중소벤처기업부 장관"), ("중소벤처기업부", "장관", "known"))
        self.assertEqual(sp.split("창업진흥원장"), ("창업진흥원", "장", "known"))

    def test_ceo_titles_are_split_too(self):
        """'~장'만 보고 만든 시험(78개)에 없던 대표이사도 뗀다(2026-12-03 과적합 점검에서 찾음)."""
        sp = splitter(["울산창조경제혁신센터", "(재)울산창조경제혁신센터 대표이사", "(재)울산창조경제혁신센터대표이사"])
        self.assertEqual(sp.split("(재)울산창조경제혁신센터 대표이사"), ("(재)울산창조경제혁신센터", "대표이사", "known"))
        self.assertEqual(sp.split("(재)울산창조경제혁신센터대표이사"), ("(재)울산창조경제혁신센터", "대표이사", "known"))

    def test_prefers_longer_org_name_over_truncated_node(self):
        sp = splitter(["성남산업진흥", "성남산업진흥원", "(재)성남산업진흥원장"])
        self.assertEqual(sp.split("(재)성남산업진흥원장"), ("(재)성남산업진흥원", "장", "known"))

    def test_names_without_title_are_untouched(self):
        sp = splitter(["서울경제진흥원"])
        self.assertEqual(sp.split("서울경제진흥원"), ("서울경제진흥원", None, "none"))
        self.assertEqual(sp.split(""), ("", None, "empty"))


class CleanNameTests(unittest.TestCase):
    def test_label_spaces_and_doubling(self):
        self.assertEqual(O.clean_name("공고 기업(기관)명 : 사단법인 단디벤처포럼"), "사단법인 단디벤처포럼")
        self.assertEqual(O.clean_name("이화여자대학교  창업지원단"), "이화여자대학교 창업지원단")
        self.assertEqual(O.clean_name("국립순천대학교 창업지원단장국립순천대학교 창업지원단장"), "국립순천대학교 창업지원단장")
        self.assertEqual(O.clean_name("서울경제진흥원"), "서울경제진흥원")
        self.assertEqual(O.clean_name("하하하하"), "하하하하")  # 짧은 반복은 이름일 수 있어 두지 않는다
        self.assertIsNone(O.clean_name(None))


class LlmTests(unittest.TestCase):
    def test_majority_and_table(self):
        answers = iter([{"org": "한국도로공사", "title": "사장"}, {"org": "한국도로공사 ", "title": "사장"}, {"org": "한국도로", "title": "공사 사장"}])
        sp = splitter(ask=lambda n: next(answers))
        self.assertEqual(sp.split("한국도로공사 사장"), ("한국도로공사", "사장", "llm"))
        self.assertEqual(sp.new_entries["한국도로공사 사장"]["org"], "한국도로공사")
        # 표에 남아 다시 묻지 않는다
        sp2 = splitter(ask=lambda n: self.fail("다시 물으면 안 된다"), table=sp.table)
        self.assertEqual(sp2.split("한국도로공사 사장"), ("한국도로공사", "사장", "table"))

    def test_rejects_answers_that_change_letters(self):
        sp = splitter(ask=lambda n: {"org": "성남산업진흥원", "title": "장"})  # 원문에 없는 '원'을 넣었다
        self.assertEqual(sp.split("성남산업진흥장"), ("성남산업진흥장", None, "llm_undecided"))
        self.assertNotIn("성남산업진흥장", sp.table)  # 잘못된 답은 확정 '직함 없음'으로 저장하지 않는다

    def test_no_majority_keeps_raw_name(self):
        answers = iter([{"org": "마포비즈플라자", "title": "센터장"}, {"org": "마포비즈플라자센터", "title": "장"}, {}])
        sp = splitter(ask=lambda n: next(answers))
        self.assertEqual(sp.split("마포비즈플라자센터장"), ("마포비즈플라자센터장", None, "llm_undecided"))
        self.assertNotIn("마포비즈플라자센터장", sp.new_entries)

    def test_transient_failure_is_retried_after_recovery(self):
        def failed(_):
            raise ConnectionError("synthetic transient failure")

        name = "가상지원기관 대표이사"
        sp = splitter(ask=failed)
        self.assertEqual(sp.split(name), (name, None, "llm_undecided"))
        self.assertNotIn(name, sp.table)
        sp.ask = lambda _: {"org": "가상지원기관", "title": "대표이사"}
        self.assertEqual(sp.split(name), ("가상지원기관", "대표이사", "llm"))
        self.assertEqual(sp.table[name]["decision_status"], "confirmed_split")

    def test_confirmed_no_title_is_cached_without_retry(self):
        name = "가상기관장"
        sp = splitter(ask=lambda _: {"org": name, "title": None})
        self.assertEqual(sp.split(name), (name, None, "llm_no_title"))
        self.assertEqual(sp.table[name]["decision_status"], "confirmed_no_title")
        cached = splitter(table=sp.table, ask=lambda _: self.fail("확정 결과는 다시 묻지 않음"))
        self.assertEqual(cached.split(name), (name, None, "table"))

    def test_legacy_null_cache_is_not_treated_as_confirmed(self):
        name = "가상지원기관 대표이사"
        sp = splitter(table={name: {"org": name, "title": None}},
                      ask=lambda _: {"org": "가상지원기관", "title": "대표이사"})
        self.assertEqual(sp.split(name), ("가상지원기관", "대표이사", "llm"))

    def test_two_valid_votes_survive_one_network_error(self):
        replies = iter([None, {"org": "가상기관", "title": "대표"}, {"org": "가상기관", "title": "대표"}])

        def ask(_):
            value = next(replies)
            if value is None:
                raise TimeoutError("synthetic timeout")
            return value

        sp = splitter(ask=ask)
        self.assertEqual(sp.split("가상기관 대표"), ("가상기관", "대표", "llm"))

    def test_malformed_response_is_not_cached_as_a_negative(self):
        for result in ({}, {"org": "다른 이름", "title": None}, "not a JSON object"):
            with self.subTest(result=result):
                sp = splitter(ask=lambda _: result)
                self.assertEqual(sp.split("가상기관 대표")[0], "가상기관 대표")
                self.assertNotIn("가상기관 대표", sp.new_entries)

    def test_rejects_tail_that_is_not_a_title(self):
        sp = splitter(ask=lambda n: {"org": "서울바이오", "title": "허브사업단"})
        self.assertIsNone(O.split_by_llm("서울바이오허브사업단", sp.ask))

    def test_rejects_tail_with_several_orgs(self):
        raw = "기후에너지환경부장관 / 지식재산처장 / 서울경제진흥원 대표이사"
        self.assertIsNone(O.split_by_llm(raw, lambda n: {"org": "기후에너지환경부", "title": "장관 / 지식재산처장 / 서울경제진흥원 대표이사"}))

    def test_table_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.json"
            O.save_table({"통영시장": {"org": "통영시", "title": "시장"}}, p)
            self.assertEqual(O.load_table(p), {"통영시장": {"org": "통영시", "title": "시장"}})
            self.assertIn("entries", json.loads(p.read_text(encoding="utf-8")))


class PreprocessHookTests(unittest.TestCase):
    def test_split_org_titles_updates_names_roles_and_executor(self):
        import preprocess_notices as P
        from graphrag.regions import RegionGraph

        notices = [
            {"notice_id": "A", "org_names": ["중소벤처기업부 장관"], "org_role_titles": [None], "org_flags": [], "executor_org_name": "(재)인천테크노파크원장"},
            {"notice_id": "B", "org_names": ["중소벤처기업부"], "org_role_titles": [None], "org_flags": [], "executor_org_name": "인천테크노파크"},
            {"notice_id": "C", "org_names": ["창업진흥원"], "org_role_titles": ["원장"], "org_flags": ["title_split"], "executor_org_name": None},
        ]
        orig = O.TABLE
        try:
            O.TABLE = Path(tempfile.gettempdir()) / "org_title_table_test_unused.json"
            rep = P.split_org_titles(notices, RegionGraph(), use_llm=False)
        finally:
            O.TABLE = orig
        self.assertEqual(notices[0]["org_names"], ["중소벤처기업부"])
        self.assertEqual(notices[0]["org_role_titles"], ["장관"])
        self.assertIn("title_split_known", notices[0]["org_flags"])
        self.assertEqual((notices[0]["executor_org_name"], notices[0]["executor_role_title"], notices[0]["executor_org_raw"]),
                         ("(재)인천테크노파크", "원장", "(재)인천테크노파크원장"))
        self.assertEqual(notices[2]["org_names"], ["창업진흥원"])  # 이미 뗀 것은 그대로
        self.assertEqual(rep["split"], 2)
        self.assertFalse(rep["llm"]["enabled"])


if __name__ == "__main__":
    unittest.main()
