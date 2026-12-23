"""중소벤처24 자동 판단(tools/smes24_auto.py): 확실한 새 공고만 넣고, 애매하면 넣지 않는다."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import preprocess_notices as PN  # noqa: E402
from tools import smes24_auto as A  # noqa: E402

TODAY = date(2027, 1, 5)
KNOWN = ["2027년 스마트공장 구축지원사업 모집 공고", "2027년 신성장 분야 혁신기업 육성 참여기업 모집 공고", "[경기] 화성시 2027년 유기농업자재 지원사업 신청 공고",
         "2027년 일본 도쿄 K-ITㆍAI DX시장 전략진출 수출컨소시엄 일본 도쿄 춘계 참가기업 모집", "2026년 청년창업사관학교 입교생 모집"]


def row(**kw) -> dict:
    return {**dict.fromkeys(A.KEEP), "pblancSeq": 900000001, "pblancNm": "[가나전자] 2027년 냉동물류 로봇 실증 지원사업 공고", "cntcInsttNm": "스마트공장",
            "sportInsttNm": "중소기업기술정보진흥원", "pblancBgnDt": "2027-01-04", "pblancEndDt": "2027-01-29", "bizType": "기술", "updDt": "2027-01-05 09:01:16.5",
            "pblancDtlUrl": "/usr/bg/ba/ma/bsnsPbancDtl?pbancId=2027-N-0001&amp;pbancSn=1", "sportTrget": "국내 중소·중견 제조기업 " * 6,
            "sportCnts": "냉동물류 로봇 구축 비용 지원 " * 6, **kw}


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.known = A.Known(KNOWN)

    def judge(self, **kw):
        return A.judge(row(**kw), self.known, TODAY)

    def test_clear_new_notice_is_added(self):
        self.assertEqual(self.judge(), ("add", ""))

    def test_held_when_unsure(self):
        for kw, why in (({"cntcInsttNm": "소상공인 마당"}, "사이트"), ({"pblancEndDt": None}, "날짜 없음"), ({"pblancEndDt": "2099-12-31"}, "이상함"),
                        ({"pblancEndDt": "2027-12-31"}, "이상함"), ({"sportTrget": "", "sportCnts": ""}, "본문"),
                        ({"reqstRcept": "신청기간 : 2027. 1. 4.(월) ~ 1. 15.(금) 18시"}, "본문의 마감일"), ({"pblancDtlUrl": ""}, "주소"),
                        ({"pblancNm": '2027년 신성장 분야 혁신기업 육성 "신약개발" 참여기업 모집공고'}, "비슷한"),
                        ({"pblancNm": "2027 일본 도쿄 K-IT･AI  DX시장 전략진출 수출컨소시엄"}, "비슷한")):
            v, reason = self.judge(**kw)
            self.assertEqual(v, "hold", kw)
            self.assertIn(why, reason, kw)

    def test_skipped(self):
        for kw in ({"pblancDtlUrl": "https://www.bizinfo.go.kr/x?pblancId=PBLN_1"}, {"cntcInsttNm": ""}, {"pblancNm": " "}, {"pblancNm": None}, {"pblancEndDt": "2027-01-04"},
                   {"pblancNm": "[가나] (선정기업대상) 2027 대중소 상생형 구축 사업"}, {"pblancNm": "2027년 스마트공장 구축지원사업 공고"}):
            self.assertEqual(self.judge(**kw)[0], "skip", kw)

    def test_same_end_date_in_text_is_ok(self):
        for t in ("신청기간 : 공고일 ~ ’27. 1. 29.(금) 17시", "접수기간) 2027년 1월 4일(월) ~ 1월 29일(금)", "모집기간 2027/01/04 ~ 2027/01/29",
                  "신청기간 : 1. 4. ~ 1. 29. 18:00까지"):
            self.assertEqual(self.judge(reqstRcept=t)[0], "add", t)

    def test_regions(self):
        for kw, want in (({"pblancNm": "2027년 경남형 컨설팅"}, ["경남"]), ({"pblancNm": "(충북) 2027년 AI 지원"}, ["충북"]),
                         ({"sportTrget": "대구·경상북도 소재 식품 관련 중소기업"}, ["대구", "경북"]), ({"sportTrget": "서울에서 설명회를 엽니다"}, []),
                         ({"sportTrget": "서울을 제외한 지역 내 중소기업"}, []), ({"sportTrget": "경기도 광주시 소재 기업"}, ["경기"]),
                         ({"pblancNm": "2027년 경기 침체 극복 지원"}, []), ({"pblancNm": "2027 창업 대전 참가기업 모집"}, []),
                         ({"pblancNm": "2027년 경기 지역 수출 지원"}, ["경기"])):
            self.assertEqual(A.regions(row(**kw)), want, kw)


class DecideTest(unittest.TestCase):
    def decide(self, rows, titles=KNOWN, before=(), curated=()):
        return A.decide(rows, A.Known(titles), list(before), list(curated), TODAY)

    def test_keeps_previous_and_updates_deadline(self):
        first, rep = self.decide([row()])
        self.assertEqual(rep["added"], ["900000001"])
        again, rep = self.decide([row(pblancEndDt="2027-02-10")], before=first)
        self.assertEqual((rep["added"], rep["updated"], len(again)), ([], 1, 1))
        self.assertEqual(again[0]["checked"]["application_end"], "2027-02-10")
        same, _ = self.decide([], before=first)
        self.assertEqual(same, first)

    def test_changed_after_added(self):
        first, _ = self.decide([row()])
        out, _ = self.decide([row(pblancEndDt="2027-01-04")], before=first)  # 일찍 마감: 옛 마감일(1-29)로 모집 중이라고 보이면 안 된다
        self.assertEqual(out[0]["checked"]["application_end"], "2027-01-04")
        out, rep = self.decide([row(pblancEndDt="2099-12-31")], before=first)  # 마감일을 믿을 수 없게 됐다
        self.assertEqual((out, rep["withdrawn"], len(rep["held"])), ([], ["900000001"], 1))

    def test_drops_when_other_source_publishes_it(self):
        first, _ = self.decide([row()])
        out, rep = self.decide([], titles=[*KNOWN, "2027년 냉동물류 로봇 실증 지원사업 모집 공고"], before=first)
        self.assertEqual((out, rep["dropped_duplicates"]), ([], 1))
        out, rep = self.decide([], titles=[*KNOWN, "[경기] 냉동물류 로봇 실증 지원사업 참여기업 모집 (2차)"], before=first)  # 똑같지 않아도
        self.assertEqual((out, rep["dropped_duplicates"]), ([], 1))

    def test_curated_notice_and_repeated_title_are_not_added(self):
        self.assertEqual(self.decide([row()], curated=[row()])[0], [])
        out, _ = self.decide([row(), row(pblancSeq=900000002), row(pblancSeq=900000003, pblancNm="[다라전자] 2027년 냉동물류 로봇 실증 지원사업 공고")])
        self.assertEqual([r["pblancSeq"] for r in out], [900000001, 900000003])

    def test_added_notice_goes_through_cleaning(self):
        records, _ = self.decide([row()])
        with tempfile.TemporaryDirectory() as d:
            main, auto = Path(d) / "notices.jsonl", Path(d) / "auto.jsonl"
            line = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
            auto.write_text(line, encoding="utf-8")
            n, c = PN.clean_smes24(main, TODAY.isoformat(), auto)  # 고른 파일이 없어도 된다
            self.assertEqual((len(n), n[0]["is_open"], n[0]["application_end"]), (1, True, "2027-01-29"))
            self.assertEqual(n[0]["detail_url"], "https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPbancDtl?pbancId=2027-N-0001&pbancSn=1")
            self.assertTrue(c)
            main.write_text(line, encoding="utf-8")
            self.assertEqual(len(PN.clean_smes24(main, TODAY.isoformat(), auto)[0]), 1)


class MainTest(unittest.TestCase):
    def run_main(self, rows, titles, age=0):
        with tempfile.TemporaryDirectory() as d:
            auto = Path(d) / "auto.jsonl"
            auto.write_text("앞 내용", encoding="utf-8")
            with mock.patch.multiple(A, AUTO=auto, REPORT=Path(d) / "r.json", known_titles=lambda: titles, collected_on=lambda: datetime.now().date() - timedelta(days=age), fetch_rows=lambda *_: rows), \
                    mock.patch.object(sys, "argv", ["x"]):
                with self.assertRaises(SystemExit):
                    A.main()
            self.assertEqual([p.name for p in Path(d).iterdir()], ["auto.jsonl"])
            self.assertEqual(auto.read_text(encoding="utf-8"), "앞 내용")

    def test_stops_without_changes_when_input_is_missing(self):
        self.run_main([row()], KNOWN)  # 비교할 공고가 너무 적다
        many = [f"공고 {i}" for i in range(1500)]
        self.run_main([], many)  # 응답이 비었다
        self.run_main([row()], many, age=5)  # 비교할 자료가 오래됐다


if __name__ == "__main__":
    unittest.main()
