"""통합공고·세부사업(F6.3)과 정정·연장·재공고·추가 모집 연결(F6.4): 확실한 것만 잇는지 본다. 데이터·DB 없이 돈다."""
import importlib.util
import unittest
from types import SimpleNamespace

from api.services.notice_links import mark_of, revision_pairs, umbrella_parents
from tools.graphrag.orgs import org_key


def n(nid, title, start="2026-11-01", org="서울경제진흥원", is_open=True):
    return {"notice_id": f"BIZINFO:{nid}", "source": "BIZINFO", "title": title, "org": org, "published_at": start,
            "deadline": "2026-12-31", "is_open": is_open}


def pairs(*ns, skip=None):
    return [(a.split(":")[1], b.split(":")[1], k) for a, b, k in revision_pairs(ns, org_key, skip)]


BASE = "2026년 수출기업 해외마케팅 지원사업 참여기업 모집"


class TestRules(unittest.TestCase):
    def test_mark(self):
        for title, want in ((f"{BASE} 변경 공고", "CORRECTED"), (f"{BASE} 연장 공고", "EXTENDED"), (f"{BASE} 재공고", "REPOSTED"),
                            (f"{BASE}(추가모집)", "ADDITIONAL"), (f"{BASE} 공고", None), (None, None)):
            self.assertEqual(mark_of(title), want, title)

    def test_pair_needs_mark_and_same_name_and_org(self):
        first, fixed = n(1, f"{BASE} 공고"), n(2, f"{BASE} 변경 공고", "2026-11-10")
        self.assertEqual(pairs(fixed, first), [("1", "2", "CORRECTED")])  # 넣은 순서와 무관
        self.assertEqual(pairs(first, n(2, f"{BASE} 공고", "2026-11-10")), [])                      # 표시가 없다
        self.assertEqual(pairs(first, {**fixed, "org": "부산경제진흥원"}), [])                        # 기관이 다르다
        self.assertEqual(pairs(first, {**fixed, "source": "KSTARTUP"}), [])                         # 포털이 다르다
        self.assertEqual(pairs(first, n(2, f"{BASE.replace('2026', '2025')} 변경 공고", "2026-11-10")), [])  # 연도가 다르다
        self.assertEqual(pairs(first, {**fixed, "published_at": "2028-01-01"}), [])                 # 1년 넘게 떨어졌다
        self.assertEqual(pairs(first, {**fixed, "published_at": None}), [])                         # 시기를 모른다
        self.assertEqual(pairs(first, fixed, skip={"BIZINFO:1": "BIZINFO:2"}), [])                  # 이미 같은 공고로 안다

    def test_repeated_mark(self):
        a, b = n(1, f"{BASE}(추가모집)"), n(2, f"{BASE}(추가모집)", "2026-11-20")
        self.assertEqual(pairs(a, b), [])  # 서로 다른 모집일 수 있다
        self.assertEqual(pairs(n(1, f"{BASE} 변경 공고"), n(2, f"{BASE} 변경 공고", "2026-11-20")), [("1", "2", "CORRECTED")])

    def test_umbrella_parent_only_when_named(self):
        head = n(1, "2026년 스마트 제조혁신 지원사업 통합 공고")
        sub = n(2, "제조 멘토단 활용지원(2026년 스마트 제조혁신 지원사업 통합 공고)")
        other = n(3, "제조 멘토단 활용지원(2026년 다른 지원사업 통합 공고)")
        self.assertEqual(umbrella_parents([sub, other, head], org_key), {"BIZINFO:2": "BIZINFO:1"})


@unittest.skipUnless(importlib.util.find_spec("pydantic_settings"), "pydantic-settings가 없다")
class TestRelatedLinks(unittest.TestCase):
    def related(self, notices, nid, raw=None, dup=None):
        from api.schemas.notices import NoticeRelatedResponse
        from api.services.notices import NoticeService

        engine = SimpleNamespace(notices=notices, chunks=[], by_id={x["notice_id"]: x for x in notices}, is_open=lambda x: x["is_open"],
                                 duplicate_of=dup or {})
        return NoticeRelatedResponse(**NoticeService(engine, raw=raw or {}, today="2026-12-01").related(f"BIZINFO:{nid}"))

    def test_linked_not_repeated_as_similar(self):
        ns = [{**x, "related_group_id": "G"} for x in (n(1, f"{BASE} 공고"), n(2, f"{BASE} 변경 공고", "2026-11-10"), n(3, f"{BASE} 2차 공고"))]
        r = self.related(ns, 1)
        self.assertEqual((r.links.following.notice_id, r.links.following.kind, r.links.previous), ("BIZINFO:2", "CORRECTED", None))
        self.assertEqual([i.notice_id for i in r.items], ["BIZINFO:3"])
        self.assertEqual(self.related(ns, 2).links.previous.notice_id, "BIZINFO:1")

    def test_program_uses_portal_flag_only(self):
        ns = [n(1, "가 사업 공고"), n(2, "나 사업 공고"), n(3, "다 사업 공고", is_open=False), n(4, "라 사업 공고")]
        raw = {f"BIZINFO:{i}": {"is_integrated": True, "program_name": "창업패키지"} for i in (1, 2, 3)}
        raw["BIZINFO:4"] = {"is_integrated": False, "program_name": "창업패키지"}
        r = self.related(ns, 1, raw).links
        self.assertEqual((r.program_name, r.program_total, r.program_open, [i.notice_id for i in r.program_items]), ("창업패키지", 2, 1, ["BIZINFO:2"]))
        self.assertIsNone(self.related(ns, 4, raw).links.program_name)

    def test_edited_later_day_only(self):
        for when, want in (("2026-11-01T18:00:00+09:00", None), ("2026-11-05T09:00:00+09:00", "2026-11-05")):
            r = self.related([n(1, "가 사업 공고")], 1, {"BIZINFO:1": {"source_updated_at": when}})
            self.assertEqual(r.links.edited_on, want)

    def test_duplicate_points_to_kept(self):
        ns = [n(1, "가 사업 공고"), n(2, "가 사업 공고")]
        self.assertEqual(self.related(ns, 1, dup={"BIZINFO:1": "BIZINFO:2"}).links.same_as.notice_id, "BIZINFO:2")


if __name__ == "__main__":
    unittest.main()
