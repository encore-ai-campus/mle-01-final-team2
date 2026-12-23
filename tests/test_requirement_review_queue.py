"""요건 검수 큐(B-3 ②) 시험. 합성 공고·청크만 쓴다(실제 검수 결과 아님). 네트워크·모델 없이 돈다.

실행: python -m unittest tests.test_requirement_review_queue -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import requirement_review_queue as Q  # noqa: E402
from tools.ingest_condition_gold_reviews import make_id  # noqa: E402

NID = "BIZINFO:TEST1"
ELIG = "대구광역시 소재 창업 3년 이내 기업. 업력 계산은 사업자등록일 기준."
EXCL = "국세·지방세 체납 기업은 신청할 수 없습니다(제외 대상)."
CHUNKS = [
    {"chunk_id": f"{NID}#apply_method:0", "notice_id": NID, "section": "apply_method", "text": "온라인으로 접수합니다. 사업계획서를 제출합니다."},
    {"chunk_id": f"{NID}#att_exclusion@f0-1:0", "notice_id": NID, "section": "att_exclusion@f0-1", "text": EXCL},
    {"chunk_id": f"{NID}#eligibility_api:0", "notice_id": NID, "section": "eligibility_api", "text": ELIG},
    {"chunk_id": f"{NID}#att_eligibility@f0-2:0", "notice_id": NID, "section": "att_eligibility@f0-2", "text": ELIG},  # 같은 글 → 한 번만
    {"chunk_id": f"{NID}#att_eligibility@f0-3:0", "notice_id": NID, "section": "att_eligibility@f0-3", "text": "짧음"},
]
NOTICE = {"notice_id": NID, "title": "합성 공고", "source": "BIZINFO", "deadline": "2026-12-01", "detail_url": "https://example.org/1",
          "conditions": [], "text_requirements": "unparsed"}


def fake_extract(text, notice_id, source, origin, section, kind):
    """규칙 추출기 대역: '3년 이내'와 '체납'을 후보로 낸다. char_start는 구역 글 기준."""
    out = []
    for quote, attr, op, val in (("창업 3년 이내", "business_age", "LTE", {"value": 3, "unit": "YEAR"}),
                                 ("체납 기업은 신청할 수 없습니다", "exclusion", "TEXT_ONLY", {"text_only": True})):
        i = text.find(quote)
        if i >= 0:
            out.append({"rule_id": attr, "attribute": attr, "operator": op, "value": val, "concept": None, "ambiguous": False,
                        "evidence_text": quote, "char_start": 0})
    return out


def row():
    return Q.queue_row(NOTICE, CHUNKS, True, "2026-11-24", extract=fake_extract)


def verify(r, conds, whole=True, logic=None):
    def mark_reviewed(node):
        if node.get("node_type") == "LOGICAL_GROUP":
            node["review_status"] = "VERIFIED"
            for child in node.get("children", []):
                mark_reviewed(child)
        return node

    """검수자가 하는 일: 조건을 적고 VERIFIED로 바꾼다."""
    r = json.loads(json.dumps(r))
    r.update(gold_conditions=conds, review_status="VERIFIED", adjudication_status="REVIEWED_COMPLETE", reviewer="검수자A",
             reviewed_at="2026-11-28T10:00:00+09:00", whole_notice_conditions_complete=whole,
             gold_logic_roots=[mark_reviewed(json.loads(json.dumps(root))) for root in (logic or [])])
    return r


def cond(r, quote, ctype, field, op, value, unit=None):
    s = r["source_text"].index(quote)
    e = s + len(quote)
    return {"gold_condition_id": make_id(NID, ctype, s, e, quote), "condition_type": ctype, "field": field, "category": field,
            "operator": op, "value": value, "unit": unit, "raw_text": quote, "source_field": Q.SOURCE_FIELD,
            "evidence_reference": {"start_char": s, "end_char": e}, "reference_date_type": "UNKNOWN", "review_status": "VERIFIED",
            "review_comment": None}


class TestBuild(unittest.TestCase):
    def test_source_text_keeps_chunk_text_and_offsets(self):
        text, segs = Q.compose_source(CHUNKS)
        self.assertEqual([s["section"] for s in segs], ["eligibility_api", "att_exclusion@f0-1"])  # 순서·중복·짧은 글·신청 방법 제외
        for s, src in zip(segs, (ELIG, EXCL)):
            self.assertEqual(text[s["start"]:s["end"]], src)
        self.assertEqual(segs[1]["condition_type"], "EXCLUSION")

    def test_rule_prefill_anchors_in_source_and_is_not_decision(self):
        r = row()
        self.assertEqual(len(r["prefill_candidates"]), 2)
        for c in r["prefill_candidates"]:
            ref = c["evidence_reference"]
            self.assertEqual(r["source_text"][ref["start_char"]:ref["end_char"]], c["raw_text"])
            self.assertFalse(c["decision_possible"])
        self.assertEqual({c["condition_type"] for c in r["prefill_candidates"]}, {"ELIGIBILITY", "EXCLUSION"})
        self.assertEqual(r["review_status"], "UNREVIEWED")

    def test_qualitative_eligibility_is_preserved_as_unreviewed_text_candidate(self):
        text = "온라인 판매 가능한 소비재를 제조·판매하고 플랫폼 방송 등급 이상을 보유한 기업"
        seg = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}
        candidates = Q.rule_prefill(NID, "BIZINFO", text, [seg])
        candidate = next(c for c in candidates if c["attribute"] == "qualitative_qualification")
        ref = candidate["evidence_reference"]
        self.assertEqual(text[ref["start_char"]:ref["end_char"]], candidate["raw_text"])
        self.assertEqual(candidate["condition_text"], text)
        self.assertEqual(candidate["logic_relation_status"], "UNRESOLVED")
        self.assertEqual(candidate["review_status"], "UNREVIEWED")
        self.assertFalse(candidate["decision_possible"])

    def test_post_award_recovery_text_is_not_prefilled_as_eligibility_exclusion(self):
        text = "지원 불가 사유가 선정 이후 발생하면 지원금 환수 조치가 있을 수 있습니다."
        seg = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}
        candidates = Q.rule_prefill(NID, "BIZINFO", text, [seg])
        self.assertFalse([c for c in candidates if c["attribute"] == "exclusion"])

    def test_p2_target_text_conditions_are_review_only_and_exclusions_stay_negative(self):
        examples = [
            "Knowledge-based, ICT, and BT related venture and small businesses",
            "Company technology must be included in the 38 climate technology categories and have environmental relevance",
            "Prospective entrepreneurs or startups with less than 7 years of business history wishing to enter the Korean market",
            "Products or services being prepared for launch",
            "A company with a social venture determination notice; move its business address within 30 days",
            "Business registration completed; able to move the registered headquarters within two months",
        ]
        for index, text in enumerate(examples):
            with self.subTest(text=text):
                seg = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}
                candidates = Q.rule_prefill(f"KSTARTUP:P2-{index}", "KSTARTUP", text, [seg])
                matches = [c for c in candidates if c["attribute"] == "qualitative_qualification"]
                self.assertTrue(matches)
                for candidate in matches:
                    ref = candidate["evidence_reference"]
                    self.assertEqual(text[ref["start_char"]:ref["end_char"]], candidate["raw_text"])
                    self.assertEqual(candidate["review_status"], "UNREVIEWED")
                    self.assertFalse(candidate["decision_possible"])
                    self.assertEqual(candidate["logic_relation_status"], "UNRESOLVED")

        excluded = "Prospective entrepreneurs and sole proprietors are not eligible to apply"
        seg = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(excluded)}
        candidates = Q.rule_prefill("KSTARTUP:P2-EXCLUDED", "KSTARTUP", excluded, [seg])
        self.assertFalse([c for c in candidates if c["attribute"] == "qualitative_qualification"])
        self.assertFalse([c for c in candidates if c["attribute"] == "business_type"])

    def test_llm_proposal_anchored_only_when_unique(self):
        text = "대구 소재 기업. 대구 소재 기업. 업력 5년 미만."
        out, unanchored = Q.proposal_prefill(NID, text, [{"condition_id": "C1", "field": "BUSINESS_LOCATION", "raw_text": "대구 소재 기업"},
                                                         {"condition_id": "C2", "field": "BUSINESS_AGE", "raw_text": "업력 5년 미만"}])
        self.assertEqual(unanchored, 1)  # 두 번 나오는 근거는 첫 위치를 고르지 않는다
        self.assertIsNone(out[0]["evidence_reference"])
        self.assertTrue(out[1]["anchored"])

    def test_llm_units_become_codes(self):
        self.assertEqual(Q.normalize_unit(3, "억원"), (300000000, "KRW"))
        self.assertEqual(Q.normalize_unit(5, "명"), (5, "PERSON"))
        self.assertEqual(Q.normalize_unit(10, "%"), (10, "PERCENT"))
        self.assertEqual(Q.normalize_unit({"lower": {"value": 1, "inclusive": True}}, "백만원"),
                         ({"lower": {"value": 1000000, "inclusive": True}}, "KRW"))
        self.assertEqual(Q.normalize_unit(7, "YEAR"), (7, "YEAR"))  # 이미 코드면 그대로
        out, _ = Q.proposal_prefill(NID, "매출 3억원 이상", [{"field": "REVENUE", "value": 3, "unit": "억원", "raw_text": "매출 3억원 이상"}])
        self.assertEqual((out[0]["value"], out[0]["unit"], out[0]["unit_raw"]), (300000000, "KRW", "억원"))

    def test_real_rule_extractor_gives_condition_phrase(self):
        """실제 규칙 추출기: 조건 문구 위치는 문장 안의 좁은 위치이고, 법령 이름 속 규모 낱말은 후보가 아니다.
        규모 낱말 앞의 근거 법령("…에 따른")은 조건 문구에 같이 넣는다(정답 근거 범위와 맞춤)."""
        text = "「중소기업기본법」 제2조에 따른 중소기업 중 창업 7년 미만의 기업\n대표자 만 39세 이하"
        seg = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}
        cands = {c["rule_id"]: c for c in Q.rule_prefill(NID, "BIZINFO", text, [seg])}
        for rule, phrase in (("bage_years", "창업 7년 미만의 기업"), ("founder_age", "만 39세 이하"), ("company_size", "「중소기업기본법」 제2조에 따른 중소기업")):
            ref = cands[rule]["condition_reference"]
            self.assertEqual(text[ref["start_char"]:ref["end_char"]], phrase)
            self.assertEqual(cands[rule]["condition_text"], phrase)
        self.assertEqual(len([c for c in Q.rule_prefill(NID, "BIZINFO", text, [seg]) if c["rule_id"] == "company_size"]), 1)  # 법령 이름 속 낱말은 따로 안 잡는다
        docs = Q.rule_prefill(NID, "BIZINFO", "사업자등록증 사본 및 확인서 제출", [{**seg, "end": 19}])
        self.assertFalse([c for c in docs if c["rule_id"] == "certification"])  # 서류 이름은 인증 조건이 아니다

    def test_business_type_region_industry_rules(self):
        """사업 형태·지역·업종 규칙(2026-12-01): 값은 정답 표기, 조건 문구는 법령·소재 문구까지."""
        text = ("경남 도내에 소재하고 있는 「소상공인기본법」 제2조에 따른 소상공인\n"
                "-「사회적기업 육성법」에 따른 (예비)사회적기업\n"
                "-「협동조합기본법」 제2조에 의한 협동조합(비영리사업자 가능)\n"
                "대한민국에 사업자로 등록된 중소ㆍ중견기업\n"
                "핀테크 분야 사업을 영위하고, 서울에 소재(본사 기준)한 기업\n"
                "- 제조업(스마트제조, 제조AI 등)\n"
                "- 중소기업기본법에 의한 중소기업\n"
                "대상 : 서울시 거주 청년")
        seg = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}
        got = [(c["attribute"], c["operator"], c["value"], c["condition_text"]) for c in Q.rule_prefill(NID, "BIZINFO", text, [seg])
               if c["attribute"] in ("region", "residence", "company_size", "business_type", "certification", "industry")]
        want = [
            ("region", "WITHIN", {"label": "경남", "name": "경상남도"}, "경남 도내에 소재하고 있는"),
            ("company_size", "IS_A", {"label": "소상공인"}, "「소상공인기본법」 제2조에 따른 소상공인"),
            # 사회적경제 기업은 인증(결정 시트 1-2 ①, 사용자 결정 2026-12-01, 팀 검토 전)
            ("certification", "IN", {"label": "사회적기업", "labels": ["사회적기업", "예비사회적기업"]}, "「사회적기업 육성법」에 따른 (예비)사회적기업"),
            ("business_type", "IS_A", {"label": "협동조합"}, "「협동조합기본법」 제2조에 의한 협동조합"),
            ("company_size", "IN", {"label": "중소기업", "labels": ["중소기업", "중견기업"]}, "중소ㆍ중견기업"),
            ("industry", "IS_A", {"label": "핀테크"}, "핀테크 분야 사업을 영위하고"),
            ("region", "WITHIN", {"label": "서울", "name": "서울특별시"}, "서울에 소재(본사 기준)한"),
            ("industry", "IS_A", {"label": "제조업"}, "제조업(스마트제조, 제조AI 등)"),
            ("residence", "WITHIN", {"label": "서울", "name": "서울특별시"}, "서울"),
        ]
        for w in want:
            self.assertIn(w, got)
        self.assertFalse([g for g in got if g[0] == "industry" and "기업" in g[2]["label"]])  # "…에 의한 중소기업" 목록 줄은 업종이 아니다
        self.assertEqual(len([g for g in got if g[2].get("label") == "중소기업" and g[1] == "IS_A"]), 1)  # 같은 구역의 같은 값은 한 번만

    def test_home_region_for_unnamed_local_words(self):
        """결정 시트 1-3 ①(사용자 결정 2026-12-01, 팀 검토 전): '도내'·'관내'·'사업장을 둔'은 소관 기관 지역으로."""
        from tools.graphrag import extract_req as xr
        home = xr.RG.find_by_name("경기도")[0]
        seg = {"start": 0, "end": 20, "section": "eligibility_api", "condition_type": "ELIGIBILITY"}
        text = "공고일 기준 도내 소재 중소기업"
        got = [c for c in Q.rule_prefill(NID, "BIZINFO", text, [{**seg, "end": len(text)}], home=home) if c["attribute"] == "region"]
        self.assertEqual([(c["value"]["name"], c["condition_text"]) for c in got], [(xr.RG.nodes[home]["name"], "도내")])
        named = "서울 소재 기업(도내 이전 예정 포함)"
        got = [c for c in Q.rule_prefill(NID, "BIZINFO", named, [{**seg, "end": len(named)}], home=home) if c["attribute"] == "region"]
        self.assertNotIn(xr.RG.nodes[home]["name"], [c["value"].get("name") for c in got])  # 지역 이름이 있는 줄은 그 이름을 쓴다
        self.assertEqual([c for c in Q.rule_prefill(NID, "BIZINFO", text, [{**seg, "end": len(text)}]) if c["attribute"] == "region"
                          and c["value"].get("label") == "도내"], [])  # 소관 지역을 모르면(테스트 공고) 내지 않는다

    def test_business_age_phrase_starts_at_nearest_word(self):
        """"예비창업자 또는 창업 1년 미만"의 조건 문구는 "창업 1년 미만"부터. "예비창업자"의 "창업"부터 잡으면 낱말이 잘린다."""
        seg = {"start": 0, "section": "eligibility_api", "condition_type": "ELIGIBILITY"}
        for text, want in [("- 틔움 : 예비창업자 또는 창업 1년 미만의 스타트업", "창업 1년 미만"),
                           ("업력 3년 이내 기업", "업력 3년 이내 기업"),
                           ("창업 후 7년 미만의 중소기업", "창업 후 7년 미만의 중소기업")]:
            got = [c for c in Q.rule_prefill(NID, "BIZINFO", text, [{**seg, "end": len(text)}]) if c["attribute"] == "business_age"]
            self.assertEqual([c["condition_text"] for c in got], [want], text)

    def test_repeats_and_region_lists(self):
        """되풀이 후보 제거·지역 나열 IN·낱말 속 형태 무시(사용자 결정 2026-12-01, 팀 검토 전)."""
        api = "「중소기업기본법」 제2조에 따른 중소기업, 중소ㆍ중견기업\n"
        att = ("「중소기업기본법」 제2조에 따른 중소기업\n나) 특별법 제2조제1호에따른중견기업\n"
               "수도권(서울특별시, 인천광역시, 경기도)에 소재하는 기업\n* 일반협동조합은 사업 대상에서 제외됨\n")
        text = api + att
        segs = [{"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(api) - 1},
                {"section": "att_eligibility@f0", "condition_type": "ELIGIBILITY", "start": len(api), "end": len(text)}]
        got = Q.rule_prefill(NID, "BIZINFO", text, segs)
        size = [(c["value"].get("labels") or [c["value"]["label"]]) for c in got if c["attribute"] == "company_size"]
        self.assertEqual(size, [["중소기업"], ["중소기업", "중견기업"]])  # 첨부의 같은 문장·목록 안 "중견기업"은 되풀이
        regions = [c for c in got if c["attribute"] == "region"]
        self.assertEqual([(c["operator"], c["value"]["labels"]) for c in regions], [("IN", ["서울특별시", "인천광역시", "경기도"])])
        self.assertFalse([c for c in got if c["attribute"] == "business_type"])  # "일반협동조합"은 협동조합 조건이 아니다

    def test_priority_open_soon_first(self):
        k_soon, _ = Q.priority({**NOTICE, "deadline": "2026-11-30"}, True, "2026-11-24")
        k_open, _ = Q.priority({**NOTICE, "deadline": "2027-03-01"}, True, "2026-11-24")
        k_closed, reasons = Q.priority(NOTICE, False, "2026-11-24")
        self.assertLess(k_soon, k_open)
        self.assertLess(k_open, k_closed)
        self.assertIn("마감·상태 미상", reasons)

    def test_service_order_nearest_deadline_then_views_then_recent(self):
        rows = [{"notice_id": n, "is_open": True, "deadline": None} for n in ("A", "B", "C", "D", "E", "F")]
        info = {"A": {"is_open": True, "deadline": "2026-12-20", "fetched_at": "2026-11-30T10:00:00+09:00"},
                "B": {"is_open": True, "deadline": "2026-12-03", "fetched_at": "2026-11-29T10:00:00+09:00"},
                "C": {"is_open": True, "deadline": None, "fetched_at": "2026-11-28T10:00:00+09:00"},
                "D": {"is_open": True, "deadline": None, "fetched_at": "2026-11-30T10:00:00+09:00"},
                "E": {"is_open": False, "deadline": "2026-12-05", "fetched_at": "2026-11-30T10:00:00+09:00"},
                "F": {"is_open": True, "deadline": "2026-11-20", "fetched_at": "2026-11-30T10:00:00+09:00"}}  # 마감 지남
        got = Q.service_order(rows, info, "2026-12-01")
        self.assertEqual([r["notice_id"] for r in got], ["B", "A", "D", "C", "E", "F"])
        self.assertEqual(got[0]["d_day"], 2)
        self.assertFalse(got[-1]["is_open"])  # 엔진 스냅샷 뒤 마감이 지나면 모집 중으로 보지 않는다
        self.assertNotIn("d_day", rows[0])  # 원래 행은 그대로

    def test_service_order_uses_view_count_when_present(self):
        rows = [{"notice_id": "A", "is_open": True, "deadline": None, "fetched_at": "2026-11-30"},
                {"notice_id": "B", "is_open": True, "deadline": None, "fetched_at": "2026-11-01", "view_count": 50}]
        self.assertEqual([r["notice_id"] for r in Q.service_order(rows, None, "2026-12-01")], ["B", "A"])

    def test_pilot_notice_goes_first(self):
        k_pilot, reasons = Q.priority(NOTICE, False, "2026-11-24", focus=True)
        k_soon, _ = Q.priority({**NOTICE, "deadline": "2026-11-30"}, True, "2026-11-24")
        self.assertLess(k_pilot, k_soon)  # 마감된 파일럿 공고도 모집 중 공고보다 앞
        self.assertEqual(reasons[0], "판정 일치율 측정 공고(파일럿)")
        self.assertIn("BIZINFO:PBLN_000000000125770", Q.pilot_ids())

    def test_rebuild_keeps_reviewer_work_and_marks_stale(self):
        r = row()
        worked = {**r, "gold_conditions": [cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")]}
        other = {**r, "notice_id": "BIZINFO:OTHER"}
        changed = {**r, "source_text": r["source_text"] + " 추가", "source_hash": "x"}
        merged, stats = Q.merge([changed], [worked, other])
        self.assertEqual(stats["kept_reviewed"], 1)
        self.assertTrue(merged[0]["stale_source"])
        self.assertEqual(merged[0]["gold_conditions"], worked["gold_conditions"])  # 덮어쓰지 않는다
        self.assertEqual(stats["dropped"], 1)  # 손대지 않은 대상 밖 행은 뺀다


class TestIngest(unittest.TestCase):
    def ingest(self, rows):
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "queue.jsonl"
            Q.write_jsonl(q, rows)
            rep = Q.ingest(q)
            applied = Q.read_jsonl(Path(d) / "service" / "reviewed_condition_gold.jsonl")
        return rep, applied

    def test_only_valid_verified_rows_are_applied(self):
        r = row()
        good = verify(r, [cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")])
        bad_span = verify({**r, "notice_id": "BIZINFO:B"}, [{**cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3), "raw_text": "다른 글"}])
        bad_id = verify({**r, "notice_id": "BIZINFO:C"}, [cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3)])  # id가 다른 공고 기준
        unverified = verify({**r, "notice_id": "BIZINFO:D"}, [{**cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3), "review_status": "UNREVIEWED"}])
        stale = {**verify({**r, "notice_id": "BIZINFO:E"}, []), "adjudication_status": "CONFIRMED_NONE_IN_PROVIDED_TEXT", "stale_source": True}
        no_reviewer = {**verify({**r, "notice_id": "BIZINFO:F"}, []), "reviewer": None}
        rep, applied = self.ingest([good, bad_span, bad_id, unverified, stale, no_reviewer, r])
        self.assertEqual([a["notice_id"] for a in applied], [NID])
        self.assertEqual(applied[0]["source_text"], r["source_text"])
        self.assertEqual(rep["applied"], 1)
        self.assertEqual(rep["verified"], 6)  # UNREVIEWED 행은 세지 않는다
        self.assertEqual({x["notice_id"] for x in rep["rejected"]}, {"BIZINFO:B", "BIZINFO:C", "BIZINFO:D", "BIZINFO:E", "BIZINFO:F"})

    def test_unreviewed_logic_is_omitted_but_verified_conditions_are_ingested(self):
        r = row()
        c = cond(r, ELIG, "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")
        unreviewed = {"node_type": "LOGICAL_GROUP", "group_id": "g", "operator": "OR", "review_status": "UNREVIEWED",
                      "children": [{"node_type": "CONDITION_REF", "condition_id": c["gold_condition_id"]},
                                   {"node_type": "CONDITION_REF", "condition_id": c["gold_condition_id"]}]}
        approved = verify(r, [c], logic=[unreviewed])
        approved["gold_logic_roots"][0]["review_status"] = "UNREVIEWED"
        with tempfile.TemporaryDirectory() as d:
            report = Q.ingest(rows=[approved], out_dir=Path(d))
            logic_rows = Q.read_jsonl(Path(d) / "reviewed_logic_gold.jsonl")
            condition_rows = Q.read_jsonl(Path(d) / "reviewed_condition_gold.jsonl")
        self.assertEqual(report["applied"], 1)
        self.assertEqual(report["with_logic"], 0)
        self.assertEqual(report["unreviewed_logic_omitted"], [NID])
        self.assertEqual(logic_rows, [])
        self.assertEqual(len(condition_rows), 1)

    def test_item_approval_ingests_verified_atoms_only_and_keeps_unreviewed_logic(self):
        r = row()
        approved = cond(r, ELIG, "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")
        pending = {**cond(r, EXCL, "EXCLUSION", "APPLICANT_TYPE", "IN", ["개인사업자"]),
                   "review_status": "UNREVIEWED"}
        logic = {"node_type": "LOGICAL_GROUP", "group_id": "partial-review", "operator": "AND",
                 "review_status": "UNREVIEWED", "children": [
                     {"node_type": "CONDITION_REF", "condition_id": approved["gold_condition_id"]},
                     {"node_type": "CONDITION_REF", "condition_id": pending["gold_condition_id"]}]}
        reviewed = verify(r, [approved, pending], whole=False, logic=[logic])
        reviewed["gold_logic_roots"][0]["review_status"] = "UNREVIEWED"

        with tempfile.TemporaryDirectory() as d:
            report = Q.ingest(rows=[reviewed], out_dir=Path(d))
            conditions = Q.read_jsonl(Path(d) / "reviewed_condition_gold.jsonl")
            logic_rows = Q.read_jsonl(Path(d) / "reviewed_logic_gold.jsonl")

        self.assertEqual(report["applied"], 1)
        self.assertEqual(report["whole_notice_complete"], 0)
        self.assertEqual(report["unreviewed_logic_omitted"], [NID])
        self.assertEqual([c["gold_condition_id"] for c in conditions[0]["gold_conditions"]],
                         [approved["gold_condition_id"]])
        self.assertEqual(logic_rows, [])

    def test_logic_must_reference_known_conditions(self):
        r = row()
        c = cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")
        bad = verify(r, [c], logic=[{"node_type": "LOGICAL_GROUP", "group_id": "g", "operator": "AND",
                                    "children": [{"node_type": "CONDITION_REF", "condition_id": "GOLD:NOPE"}]}])
        self.assertIn("논리가 없는 조건을 가리킴(GOLD:NOPE)", Q.check_row(bad))


class TestToVerdict(unittest.TestCase):
    """검수 → ingest → gold_bridge → 평가기. 공고 전체 확인이면 REQ_UNPARSED가 풀린다."""

    def run_eval(self, whole, age):
        from tools.graphrag import gold_bridge
        from tools.graphrag.evaluator import Profile, evaluate_notice
        from tools.graphrag.regions import RegionGraph

        r = row()
        atom = cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")
        reviewed = verify(r, [atom], whole=whole, logic=[{"node_type": "CONDITION_REF", "condition_id": atom["gold_condition_id"]}])
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "queue.jsonl"
            Q.write_jsonl(q, [reviewed])
            Q.ingest(q)
            g = gold_bridge.load_all(resolve_region=lambda x: (None,), service_root=Path(d))
        n = {**NOTICE, "conditions": []}
        gold_bridge.attach([n], {NID: g[NID]})
        self.assertEqual(g[NID]["review"]["split"], "SERVICE")
        return n, evaluate_notice(n, Profile(business_age_years=age), RegionGraph())

    def test_whole_notice_review_lifts_req_unparsed(self):
        n, r = self.run_eval(True, 2)
        self.assertEqual(n["text_requirements"], "reviewed")
        self.assertNotIn("REQ_UNPARSED", r["reasons"])
        self.assertEqual(r["verdict"], "ELIGIBLE")
        _, r = self.run_eval(True, 10)
        self.assertEqual(r["verdict"], "NOT_ELIGIBLE")  # 업력은 hard 조건

    def test_partial_review_keeps_needs_check(self):
        n, r = self.run_eval(False, 2)
        self.assertEqual(n["text_requirements"], "partially_reviewed")
        self.assertIn("REQ_UNPARSED", r["reasons"])
        self.assertEqual(r["verdict"], "NEEDS_CHECK")


class TestReload(unittest.TestCase):
    """API 재시작 없이 검수 결과 다시 읽기(Engine.reload_reviews). 검수를 되돌리면 원래 상태로 돌아가야 한다."""

    def test_reload_attaches_and_reverts(self):
        from datetime import date
        from unittest import mock

        from tools.graphrag import gold_bridge
        from tools.graphrag.engine import Engine

        r = row()
        reviewed = verify(r, [cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")])
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "queue.jsonl"
            Q.write_jsonl(q, [reviewed])
            Q.ingest(q)
            gold = gold_bridge.load_all(resolve_region=lambda x: (None,), service_root=Path(d))
        notice = {**NOTICE, "conditions": []}
        eng = Engine.__new__(Engine)
        eng._live, eng._as_of = False, date(2026, 11, 29)
        eng.notices = [{**notice, "is_open": True, "apply_status_kind": "DATE_RANGE"},
                       {**NOTICE, "notice_id": "BIZINFO:OTHER", "text_requirements": "unparsed",
                        "is_open": True, "apply_status_kind": "DATE_RANGE"}]
        notice = eng.notices[0]
        with mock.patch.object(gold_bridge, "load_all", return_value=gold):
            rep = Engine.reload_reviews(eng)
        self.assertEqual((rep["before"], rep["after"], rep["reviewed"]), (0, 1, 1))
        self.assertEqual(notice["text_requirements"], "reviewed")
        with mock.patch.object(gold_bridge, "load_all", return_value={}):  # 검수를 되돌림(다시 작업)
            rep = Engine.reload_reviews(eng)
        self.assertEqual((rep["before"], rep["after"]), (1, 0))
        self.assertEqual(notice["text_requirements"], "unparsed")
        self.assertNotIn("gold_requirements", notice)
        self.assertNotIn("_text_requirements_base", notice)


class TestReviewSourceCompare(unittest.TestCase):
    """검수한 뒤 공고가 바뀌었는지는 검수 화면이 보여 준 글(자격 + 첨부 구역) 전체로 견준다(2026-12-23)."""

    def attach(self, chunks, eligibility=ELIG):
        from tools.graphrag import gold_bridge
        from tools.graphrag.text_guard import fingerprint

        r = row()
        reviewed = verify(r, [cond(r, "창업 3년 이내", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "YEAR")])
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "queue.jsonl"
            Q.write_jsonl(q, [reviewed])
            Q.ingest(q)
            gold = gold_bridge.load(Path(d), ("service",), lambda x: (None,))
        notice = {**NOTICE, "eligibility_sha256": fingerprint(eligibility)}
        gold_bridge.attach([notice], gold, chunks)
        return notice

    def test_unchanged_notice_with_attachment_keeps_review(self):
        self.assertNotEqual(row()["source_text"], ELIG)  # 첨부 제외 구역까지 이은 글이다
        n = self.attach(CHUNKS)
        self.assertNotIn("review_stale", n)
        self.assertEqual(n["text_requirements"], "reviewed")

    def test_changed_text_is_still_stale(self):
        for section, new in (("att_exclusion", EXCL + " 휴업·폐업 중인 기업도 제외합니다."), ("eligibility_api", ELIG.replace("3년", "7년"))):
            chunks = [{**c, "text": new} if c["section"].split("@")[0] == section else c for c in CHUNKS]
            n = self.attach(chunks, new if section == "eligibility_api" else ELIG)
            self.assertIn("review_stale", n, section)
            self.assertNotIn("gold_requirements", n, section)
        self.assertIn("review_stale", self.attach([]))  # 견줄 글이 없으면 쓰지 않는다

    def test_source_field_name_matches_queue(self):
        from tools.graphrag import gold_bridge

        self.assertEqual(gold_bridge.QUEUE_SOURCE_FIELD, Q.SOURCE_FIELD)


class ReviewedStrengthTest(unittest.TestCase):
    """Only source-anchored, reviewed strength may override legacy defaults."""

    def example(self, strength="hard", ctype="ELIGIBILITY", whole=False):
        quote = ("메인비즈 인증 기업은 지원 제외입니다." if ctype == "EXCLUSION" else
                 "참고: 메인비즈 인증을 확인합니다." if strength == "soft" else
                 "필수: 메인비즈 인증을 보유해야 합니다.")
        text = quote + "\n대체 요건: 이노비즈 인증을 보유해야 합니다.\n참고: 이노비즈 인증이 있으면 우선 검토합니다."
        notice = {**NOTICE, "conditions": []}
        chunks = [{"chunk_id": NID + "#eligibility_api:0", "notice_id": NID,
                   "section": "eligibility_api", "text": text}]
        r = Q.queue_row(notice, chunks, True, "2026-12-07", extract=fake_extract)
        g = cond(r, quote, ctype, "CERTIFICATION", "EQ", "메인비즈")
        if strength is not None:
            g.update(strength=strength, strength_evidence=quote)
        return verify(r, [g], whole=whole)

    def evaluate(self, r, certifications, logic=None):
        from tools.graphrag import gold_bridge
        from tools.graphrag.evaluator import Profile, evaluate_notice
        from tools.graphrag.regions import RegionGraph

        if logic is not None:
            r = {**r, "gold_logic_roots": logic}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "service"
            report = Q.ingest(rows=[r], out_dir=out)
            self.assertEqual(report["applied"], 1, report)
            loaded = gold_bridge.load(Path(d), ("service",))
        notice = {**NOTICE, "conditions": []}
        gold_bridge.attach([notice], loaded)
        return evaluate_notice(notice, Profile(certifications=certifications), RegionGraph())

    def test_reviewed_mandatory_failure_is_not_eligible_even_on_partial_notice(self):
        r = self.evaluate(self.example(), [])
        self.assertEqual(r["conditions"][0].status, "UNSATISFIED")
        self.assertEqual(r["conditions"][0].strength, "hard")
        self.assertEqual(r["verdict"], "NOT_ELIGIBLE")

    def test_mandatory_pass_cannot_lift_incomplete_notice(self):
        self.assertEqual(self.evaluate(self.example(), ["메인비즈"])["verdict"], "NEEDS_CHECK")
        complete = self.example(whole=True)
        complete_logic = [{"node_type": "CONDITION_REF", "condition_id": complete["gold_conditions"][0]["gold_condition_id"]}]
        self.assertEqual(self.evaluate(complete, ["메인비즈"], complete_logic)["verdict"], "ELIGIBLE")

    def test_reference_and_legacy_default_are_not_promoted(self):
        for strength in (None, "soft"):
            with self.subTest(strength=strength):
                result = self.evaluate(self.example(strength), [])
                self.assertEqual(result["verdict"], "NEEDS_CHECK")
                self.assertEqual(result["conditions"][0].strength, "soft")

    def test_reference_override_can_keep_business_age_soft(self):
        quote = "참고: 업력 3년 미만 기업을 우선 검토합니다."
        r = Q.queue_row(NOTICE, [{"chunk_id": NID + "#eligibility_api:0", "notice_id": NID,
                                 "section": "eligibility_api", "text": quote}], True, "2026-12-07", extract=fake_extract)
        g = cond(r, quote, "ELIGIBILITY", "BUSINESS_AGE", "LT", 3, "YEAR")
        g.update(strength="soft", strength_evidence=quote)
        from tools.graphrag.gold_bridge import to_condition
        from tools.graphrag.evaluator import Profile, evaluate_gold_condition
        from tools.graphrag.regions import RegionGraph

        normalized = to_condition(g, NID, lambda _x: (None,))
        result = evaluate_gold_condition(normalized, Profile(business_age_years=9), RegionGraph())
        self.assertEqual((result.status, result.strength), ("UNSATISFIED", "soft"))

    def test_mixed_and_reference_cannot_hide_mandatory_failure(self):
        r = self.example(whole=True)
        g = cond(r, "참고: 이노비즈 인증이 있으면 우선 검토합니다.", "ELIGIBILITY", "CERTIFICATION", "EQ", "이노비즈")
        g.update(strength="soft", strength_evidence="이노비즈 인증")
        r["gold_conditions"].append(g)
        logic = [{"node_type": "LOGICAL_GROUP", "group_id": "AND", "operator": "AND", "review_status": "VERIFIED", "children": [
            {"node_type": "CONDITION_REF", "condition_id": c["gold_condition_id"]} for c in r["gold_conditions"]]}]
        self.assertEqual(self.evaluate(r, ["이노비즈"], logic)["verdict"], "NOT_ELIGIBLE")

    def test_verified_exclusion_preserves_negation_and_unknown(self):
        self.assertEqual(self.evaluate(self.example(ctype="EXCLUSION"), ["메인비즈"])["verdict"], "NOT_ELIGIBLE")
        self.assertEqual(self.evaluate(self.example(ctype="EXCLUSION"), None)["verdict"], "NEEDS_CHECK")

    def test_mandatory_or_does_not_fail_due_to_one_unsatisfied_leaf(self):
        r = self.example(whole=True)
        g = cond(r, "대체 요건: 이노비즈 인증을 보유해야 합니다.", "ELIGIBILITY", "CERTIFICATION", "EQ", "이노비즈")
        # Synthetic reviewer explicitly chooses the role; production candidates do not do this.
        g.update(strength="hard", strength_evidence="이노비즈 인증")
        r["gold_conditions"].append(g)
        logic = [{"node_type": "LOGICAL_GROUP", "group_id": "OR", "operator": "OR", "review_status": "VERIFIED", "children": [
            {"node_type": "CONDITION_REF", "condition_id": x["gold_condition_id"]} for x in r["gold_conditions"]]}]
        result = self.evaluate(r, ["이노비즈"], logic)
        self.assertEqual(result["verdict"], "ELIGIBLE")
        self.assertEqual({c.strength for c in result["conditions"]}, {"hard"})

    def test_invalid_strength_and_evidence_are_rejected_before_export(self):
        cases = [{"strength": "required"}, {"strength_evidence": "없는 원문"}, {"strength_evidence": "  "},
                 {"strength": None}, {"strength_evidence": None}]
        for update in cases:
            with self.subTest(update=update):
                r = self.example()
                r["gold_conditions"][0].update(update)
                self.assertTrue(Q.check_row(r))
                with tempfile.TemporaryDirectory() as d:
                    report = Q.ingest(rows=[r], out_dir=Path(d))
                    self.assertEqual((report["applied"], len(report["rejected"])), (0, 1))

    def test_preference_cannot_be_hardened(self):
        self.assertTrue(Q.check_row(self.example(ctype="PREFERENCE")))
        result = self.evaluate(self.example(None, ctype="PREFERENCE", whole=True), [])
        self.assertEqual(result["conditions"], [])

    def test_bridge_defends_against_invalid_review_metadata(self):
        from tools.graphrag.gold_bridge import to_condition
        from tools.graphrag.evaluator import Profile, evaluate_gold_condition
        from tools.graphrag.regions import RegionGraph

        raw = self.example()["gold_conditions"][0]
        raw["strength_evidence"] = "없는 근거"
        normalized = to_condition(raw, NID, lambda _x: (None,))
        result = evaluate_gold_condition(normalized, Profile(certifications=[]), RegionGraph())
        self.assertEqual(result.status, "UNKNOWN")
        raw["review_status"] = "UNREVIEWED"
        self.assertIsNone(to_condition(raw, NID, lambda _x: (None,)))

    def test_gold_schema_accepts_legacy_and_requires_paired_strength_evidence(self):
        from jsonschema import Draft202012Validator

        schema = json.loads((ROOT / "schemas/conditions/condition-gold-review-v1.schema.json").read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema["$defs"]["goldCondition"])
        raw = {**self.example()["gold_conditions"][0], "applicability_scope": None, "reference_date": None,
               "value_type": "STRING", "source_completeness": "PARTIAL", "decision_possible": False,
               "matched_candidate_ids": []}
        self.assertEqual(list(validator.iter_errors(raw)), [])
        legacy = {k: v for k, v in raw.items() if k not in ("strength", "strength_evidence")}
        self.assertEqual(list(validator.iter_errors(legacy)), [])
        for field in ("strength", "strength_evidence"):
            self.assertTrue(list(validator.iter_errors({k: v for k, v in raw.items() if k != field})))
        self.assertTrue(list(validator.iter_errors({**raw, "condition_type": "PREFERENCE"})))


class CertificationContextRegressionTest(unittest.TestCase):
    def candidates(self, text):
        segment = {"section": "eligibility_api", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}
        return Q.rule_prefill(NID, "BIZINFO", text, [segment], home="REGION:1100000000")

    def test_organization_and_other_entity_names_are_not_venture_certification(self):
        for text in ("한국중소벤처기업유통원 대표이사 귀하", "중소벤처기업부 지원사업 안내",
                     "지원대상: 소셜벤처기업", "지원대상: 예비벤처기업"):
            with self.subTest(text=text):
                self.assertFalse([c for c in self.candidates(text)
                                  if c["attribute"] == "certification" and c["value"].get("label") == "벤처기업"])

    def test_separator_symbols_before_certificate_are_not_name_parts(self):
        # 'ㆍ'(U+318D)·원 숫자는 isalnum()이 참이라 진짜 조건을 기관명으로 오인해 지웠다(2026-12-07)
        for text in ("소재 중소ㆍ벤처기업", "창업ㆍ벤처기업ㆍ스타트업", "중소·벤처기업", "①벤처기업 확인 기업"):
            with self.subTest(text=text):
                self.assertIn("벤처기업", [c["value"].get("label") for c in self.candidates(text)
                                         if c["attribute"] == "certification"])

    def test_organization_does_not_hide_real_certification_on_same_line(self):
        text = "중소벤처기업부 지원사업: 이노비즈 인증기업"
        cands = [c for c in self.candidates(text) if c["rule_id"] == "certification"]
        self.assertEqual([c["value"]["label"] for c in cands], ["이노비즈"])
        for candidate in cands:
            ref = candidate["condition_reference"]
            self.assertEqual(text[ref["start_char"]:ref["end_char"]], candidate["value"]["label"])
            self.assertEqual(candidate["review_status"], "UNREVIEWED")
            self.assertFalse(candidate["decision_possible"])

    def test_law_name_is_not_a_certificate_but_following_requirement_is(self):
        self.assertFalse([c for c in self.candidates("「벤처기업육성에 관한 특별법」 제2조")
                          if c["rule_id"] == "certification"])
        out = self.candidates("「벤처기업육성에 관한 특별법」에 따른 벤처기업")
        self.assertEqual(len([c for c in out if c["rule_id"] == "certification"]), 1)

    def test_real_certificate_terms_and_following_particles_are_retained(self):
        for text, label in (("벤처기업인 경우 지원", "벤처기업"), ("이노비즈 인증기업", "이노비즈"),
                            ("지원대상: 메인비즈 기업", "메인비즈"), ("소상공인 확인 보유 업체", "소상공인 확인")):
            with self.subTest(text=text):
                self.assertIn(label, [c["value"].get("label") for c in self.candidates(text)
                                      if c["rule_id"] == "certification"])


if __name__ == "__main__":
    unittest.main()
