"""graphrag 평가기·지역 계층·청크 필터 단위 시험. 실행: python tools/test_graphrag.py"""
import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from graphrag.data import _chunk  # noqa: E402
from graphrag.evaluator import (DEFAULT_OPTIONS, ELIGIBLE, NEEDS_CHECK, NOT_ELIGIBLE, SAT, UNK, UNSAT, Profile,  # noqa: E402
                                evaluate_condition, evaluate_notice, parse_age_options, parse_business_age_options)
from graphrag.regions import RegionGraph  # noqa: E402

RG = RegionGraph()


def region_cond(target, strength="soft"):
    return {"cond_id": "c1", "attribute": "region", "strength": strength, "value": {"concept_id": target}}


def age_cond(raw):
    return {"cond_id": "c2", "attribute": "business_age", "strength": "hard", "value": parse_business_age_options(raw)}


class RegionTests(unittest.TestCase):
    def test_sido_chain(self):
        sd = RG.find_by_name("성동구")[0]
        anc = RG.ancestors(sd)
        self.assertEqual(anc[sd], 0)
        self.assertEqual(anc["REGION:1100000000"], 1)
        self.assertEqual(anc["REGION:NATIONWIDE"], 2)

    def test_gwangju_group_between_gu_and_merged_city(self):
        namgu = "REGION:1227000000"
        anc = RG.ancestors(namgu)
        self.assertIn("REGION_GROUP:GWANGJU_OLD", anc)
        self.assertIn("REGION:1200000000", anc)
        self.assertNotIn("REGION_GROUP:JEONNAM_OLD", anc)
        self.assertEqual(len(RG.groups["REGION_GROUP:GWANGJU_OLD"]["members"]), 5)
        self.assertEqual(len(RG.groups["REGION_GROUP:JEONNAM_OLD"]["members"]), 22)

    def test_legacy_abbreviations(self):
        self.assertEqual(RG.resolve_abbr("광주"), "REGION_GROUP:GWANGJU_OLD")
        self.assertEqual(RG.resolve_abbr("전남광주"), "REGION:1200000000")
        self.assertIsNone(RG.resolve_abbr("없는지역"))

    def test_three_hop_limit(self):
        # 달서구 -> 대구 -> 경상권 -> 전국 은 3 hop, 4 hop 조상은 닿지 않는다
        dal = RG.find_by_name("달서구")[0]
        self.assertEqual(RG.ancestors(dal)["REGION_GROUP:GYEONGSANG"], 2)
        self.assertNotIn("REGION:NATIONWIDE", RG.ancestors(dal, max_hops=1))

    def test_no_cycles(self):
        for rid in RG.nodes:
            self.assertEqual(RG.ancestors(rid, 10)[rid], 0)
            # 자기 자신이 자신의 상위에 다시 나타나면 순환
            seen = {p for p, _ in RG.parents.get(rid, [])}
            self.assertNotIn(rid, seen)


class RegionTableTests(unittest.TestCase):
    """지역 코드표 318행, WITHIN(행정)과 MEMBER_OF(묶음) 분리(설계서 4.2 H13·H14)."""

    def test_missing_sigungu_are_now_found(self):
        for name in ("강북구", "광진구", "금천구", "연수구", "계양구", "부평구", "미추홀구", "제물포구", "영종구", "서해구", "증평군", "태안군"):
            self.assertEqual(len(RG.find_by_name(name)), 1, name)

    def test_general_gu_reaches_sido_in_three_hops(self):
        jangan = RG.find_by_name("장안구")[0]
        anc = RG.ancestors(jangan)
        self.assertEqual((anc["REGION:4111000000"], anc["REGION:4100000000"], anc["REGION:NATIONWIDE"]), (1, 2, 3))

    def test_every_region_has_exactly_one_admin_parent(self):  # 점검 V8
        for rid, n in RG.nodes.items():
            if n.get("level") in ("NATIONWIDE", "GROUP"):
                continue
            self.assertEqual(len(RG.admin_parents(rid)), 1, rid)

    def test_every_edge_endpoint_is_a_node(self):
        """전국 노드와 통합 후계(MERGED_INTO)가 실제 노드로 이어져야 한다(그래프 내보내기 점검에서 발견)."""
        self.assertIn(RG.nodes["REGION:NATIONWIDE"]["level"], ("NATIONWIDE",))
        known = set(RG.nodes) | set(RG.retired)
        for rid, parents in RG.parents.items():
            for p, _ in parents:
                self.assertIn(p, known, (rid, p))
        for rid, succ in RG.successors.items():
            for sid in succ:
                self.assertIn(sid, known, (rid, sid))

    def test_group_membership_uses_member_of_not_within(self):
        namgu = "REGION:1227000000"
        rels = {p: rel for p, rel in RG.parents[namgu]}
        self.assertEqual(rels["REGION:1200000000"], "WITHIN")
        self.assertEqual(rels["REGION_GROUP:GWANGJU_OLD"], "MEMBER_OF")
        self.assertEqual(RG.edge_basis[(namgu, "REGION_GROUP:GWANGJU_OLD", "MEMBER_OF")], "GROUP_MEMBER")

    def test_retired_regions_are_not_searchable_but_keep_successors(self):
        self.assertEqual(len(RG.retired), 33)
        self.assertNotIn("REGION:2811000000", RG.nodes)  # 옛 인천 중구
        self.assertEqual(RG.successors["REGION:2811000000"], ["REGION:2812500000", "REGION:2815500000"])
        self.assertEqual(len(RG.find_by_name("중구", "SIGUNGU")), len([r for r in RG.nodes.values() if r["name"] == "중구" and r["level"] == "SIGUNGU"]))


class ConceptsAndLawsTests(unittest.TestCase):
    """신청자 유형·인증 개념, 법령 노드, 정의 노드(설계서 4.1·4.2·4.3)."""

    @classmethod
    def setUpClass(cls):
        from graphrag import concepts_laws as C
        cls.C = C
        cls.cnodes, cls.cedges, cls.by_label = C.concepts()
        cls.lnodes, cls.ledges, cls.index, cls.pending = C.laws()
        cls.dnodes, cls.dedges, cls.notes = C.definitions(cls.by_label, cls.index)

    def test_certified_statuses_are_certification_not_applicant_type(self):
        for name in ("벤처기업", "사회적기업", "여성기업", "장애인기업", "이노비즈", "메인비즈", "소상공인확인"):
            self.assertEqual(self.by_label[name], f"CERTIFICATION:{name}")
        self.assertEqual(self.by_label["소상공인"], "APPLICANT_TYPE:소상공인")  # 규모 개념은 신청자 유형에 남는다
        self.assertNotIn("APPLICANT_TYPE:벤처기업", {n["concept_id"] for n in self.cnodes})

    def test_only_law_grounded_is_a_edges(self):
        self.assertEqual({(e["from"], e["to"]) for e in self.cedges},
                         {("APPLICANT_TYPE:소기업", "APPLICANT_TYPE:중소기업"), ("APPLICANT_TYPE:중기업", "APPLICANT_TYPE:중소기업")})

    def test_law_counts_match_collected_data(self):
        from collections import Counter
        c = Counter(n["label"] for n in self.lnodes)
        self.assertEqual((c["ExternalLaw"], c["LawArticle"], c["LawAppendix"]), (44, 2325, 59))
        self.assertEqual(len(self.ledges), 2384)  # 조문·별표마다 PART_OF 하나
        ids = [n.get("article_id") or n.get("appendix_id") or n["law_id"] for n in self.lnodes]
        self.assertEqual(len(ids), len(set(ids)))  # 같은 번호의 별표가 있어도 ID는 유일

    def test_definitions_link_only_what_exists(self):
        self.assertEqual(len(self.dnodes), 23)  # v0.1 사전 6 + v0.2 법령 7 + v0.3 추가 법령 10
        cites = [e for e in self.dedges if e["type"] == "CITES_LAW"]
        self.assertEqual(sum(":A" in e["to"] for e in cites), 23)  # 정의마다 조문 하나
        appx = {(e["from"], e["to"]) for e in cites if ":T" in e["to"]}  # 검수에서 확인한 위임 별표(설계서 §13.4)
        self.assertEqual(appx, {("DEF:1인 창조기업", "LAW:280537:T0001-00"), ("DEF:벤처기업", "LAW:287501:T0001-00"),
                                ("DEF:소상공인", "LAW:281337:T0003-00"), ("DEF:장애인기업", "LAW:281337:T0003-00")})
        self.assertEqual(sum(e["type"] == "DEFINED_BY" for e in self.dedges), 21)  # 청년창업기업·중장년창업기업은 같은 이름의 개념이 없다
        self.assertEqual(len(self.notes), 2)
        self.assertTrue(all("rule_json" not in n for n in self.dnodes))  # 원문 확인 전에는 판정 기준을 만들지 않는다

    def test_definition_review_sets_needs_review(self):
        by = {n["term"]: n for n in self.dnodes}
        self.assertEqual(sorted(t for t, n in by.items() if n["needs_review"]), ["예비창업자"])  # 검수 결과 칸이 빈 정의만 남는다
        self.assertTrue(all(n["review_status"] == "확인" and n["reviewed_at"] == "2026-11-27" for t, n in by.items() if t != "예비창업자"))
        self.assertIn("중소기업기본법 시행령 제3조(중소기업의 범위)", by["중소기업"]["delegated_basis"])
        self.assertNotIn("delegated_basis", by["협동조합"])
        self.assertTrue(all(":\\" not in s for n in self.dnodes for s in n.get("delegated_basis", []) + [n.get("review_note", "")]))  # 로컬 경로를 넣지 않는다

    def test_v03_definitions_are_verbatim_clauses(self):
        from graphrag import concepts_laws as C
        arts = {(r["doc_name"], str(r["article_no"])): r["text"] for r in C._jsonl(C.LAW_DIR / "조문.jsonl") if r.get("level") == "article"}
        defs = C.law_definitions()
        self.assertEqual(len(defs), len(C.LAW_DEFS))  # 원문에서 못 찾은 정의가 없어야 한다
        for name, legal, law, art_no, _, _ in C.LAW_DEFS:
            self.assertIn(defs[name]["text"], arts[(law, art_no)])  # 잘라 온 조항이 조문 원문 그대로다
            self.assertIn(legal, defs[name]["text"])
        self.assertNotIn("3의3.", defs["이노비즈"]["text"])  # 다음 호에서 멈춘다
        self.assertIn("나. 해당 기업에 고용된", defs["장애인기업"]["text"])  # 딸린 목은 포함
        self.assertNotIn("③", defs["자활기업"]["text"])
        self.assertIn("3년간은 소상공인으로 본다", defs["소상공인"]["text"])  # 유예 조항(제2항)까지
        self.assertIn("다. 그 밖에 지분 소유", defs["중견기업"]["text"])  # 번호 뒤 공백 없는 호도 찾는다
        self.assertNotIn("중견기업 후보기업", defs["중견기업"]["text"])
        self.assertNotIn("평가기준과 평가방법", defs["벤처기업"]["text"])  # 제2조의2 제2항은 빼고
        self.assertNotIn("사회적협동조합", defs["협동조합"]["text"])
        self.assertNotIn("청년 1인 창조기업", defs["1인 창조기업"]["text"])
        sme = defs["중소기업"]["text"]  # 용어 사전의 `[중략]` 문장 대신 조문 원문
        self.assertNotIn("[중략]", sme)
        self.assertIn("5. 「중소기업협동조합법」", sme)
        self.assertIn("5년간은 중소기업으로 본다", sme)
        self.assertNotIn("④", sme)

    def test_law_source_url_opens_collected_version(self):
        laws = [n for n in self.lnodes if n["label"] == "ExternalLaw"]
        self.assertTrue(all(n["source_url"] == f"https://www.law.go.kr/lsInfoP.do?lsiSeq={n['law_id'].split(':')[1]}" for n in laws))

    def test_every_applicant_type_with_a_law_definition_is_linked(self):
        defined = {e["from"] for e in self.dedges if e["type"] == "DEFINED_BY"}
        for name in ("소상공인", "중견기업", "벤처기업", "여성기업", "사회적기업", "협동조합", "1인 창조기업"):
            self.assertIn(self.by_label[name], defined)

    def test_v03_concepts_are_defined_by_law(self):
        from graphrag import concepts_laws as C
        defined = {e["from"] for e in self.dedges if e["type"] == "DEFINED_BY"}
        for scheme, name, _, _ in C.LAW_CONCEPTS_V03:
            self.assertEqual(self.by_label[name], f"{scheme}:{name}")
            self.assertIn(f"{scheme}:{name}", defined)  # 새 개념은 모두 법령 정의에 이어진다
        self.assertNotEqual(self.by_label["중소기업협동조합"], self.by_label["협동조합"])  # 협동조합 기본법의 협동조합과 다른 개념

    def test_citation_backlog_keeps_every_citing_notice(self):
        self.assertEqual(len(self.pending), 640)  # v0.1 543 + v0.2 추가 법령 인용 97


class ConditionSchemaTests(unittest.TestCase):
    """조건 값 스키마 통일(설계서 4.3). 옛 옵션 목록 값과 새 형식의 숫자가 같아야 한다."""

    def test_business_age_keeps_lt(self):
        from graphrag.condition_schema import unify
        legacy = parse_business_age_options("1년미만,2년미만,3년미만")
        self.assertEqual(unify("business_age", legacy), ("business_age", "LT", {"value": 3, "unit": "YEAR"}))

    def test_all_options_is_unlimited_c2(self):
        from graphrag.condition_schema import unify
        legacy = parse_business_age_options("예비창업자,1년미만,2년미만,3년미만,5년미만,7년미만,10년미만")
        attr, op, val = unify("business_age", legacy)
        self.assertEqual((attr, op, val), ("business_age", "ANY", {"all_options": True}))  # C-2 ②: 전부 선택 = 제한 없음

    def test_only_pre_founder_becomes_applicant_type(self):
        from graphrag.condition_schema import unify
        self.assertEqual(unify("business_age", parse_business_age_options("예비창업자")), ("applicant_type", "IN", {"labels": ["예비창업자"]}))

    def test_pre_founder_is_split_into_or_requirement(self):
        from graphrag.condition_schema import split_pre_founder
        age = {"attribute": "business_age", "value": parse_business_age_options("예비창업자,1년미만,3년미만")}
        other = {"attribute": "region", "value": {"concept_id": "REGION:1100000000"}}
        rest, split = split_pre_founder([age, other])
        self.assertIs(split, age)
        self.assertEqual(rest, [other])
        rest, split = split_pre_founder([{"attribute": "business_age", "value": parse_business_age_options("1년미만,3년미만")}])
        self.assertIsNone(split)  # 예비창업자 허용이 없으면 분리하지 않는다

    def test_founder_age_ranges_keep_half_open_bounds(self):
        from graphrag.condition_schema import unify
        attr, op, val = unify("founder_age", {"ranges": [(20, 40), (40, 200)]})
        self.assertEqual(op, "BETWEEN")
        self.assertEqual(val["ranges"][0], {"min": 20, "max": 40, "min_inclusive": True, "max_inclusive": False})
        self.assertIsNone(val["ranges"][1]["max"])


class ConditionTests(unittest.TestCase):
    def test_region_satisfied_with_path(self):
        r = evaluate_condition(region_cond("REGION:1100000000"), Profile(region=RG.find_by_name("성동구")[0]), RG)
        self.assertEqual(r.status, SAT)
        self.assertEqual(r.path, ["성동구", "서울특별시"])

    def test_region_user_value_above_condition_is_unknown(self):  # H3
        r = evaluate_condition(region_cond(RG.find_by_name("성동구")[0]), Profile(region="REGION:1100000000"), RG)
        self.assertEqual(r.status, UNK)

    def test_region_different_branch_unsatisfied(self):
        r = evaluate_condition(region_cond("REGION:2600000000"), Profile(region="REGION:1100000000"), RG)
        self.assertEqual(r.status, UNSAT)

    def test_region_missing_input_unknown(self):
        self.assertEqual(evaluate_condition(region_cond("REGION:1100000000"), Profile(), RG).status, UNK)

    def test_region_nationwide(self):
        self.assertEqual(evaluate_condition(region_cond("REGION:NATIONWIDE"), Profile(), RG).status, SAT)

    def test_legacy_gwangju_reviewed_group_decides(self):
        r = evaluate_condition(region_cond("REGION_GROUP:GWANGJU_OLD"), Profile(region="REGION:1227000000"), RG)
        self.assertEqual(r.status, SAT)  # 2026-12-27 옛 행정 코드로 구성원 검수
        self.assertNotIn("unreviewed_group", r.flags)
        r2 = evaluate_condition(region_cond("REGION_GROUP:GWANGJU_OLD"), Profile(region="REGION:1211000000"), RG)  # 목포시
        self.assertEqual(r2.status, UNSAT)

    def test_business_age_boundaries(self):
        c = age_cond("3년미만")
        self.assertEqual(evaluate_condition(c, Profile(business_age_years=1), RG).status, SAT)
        self.assertEqual(evaluate_condition(c, Profile(business_age_years=2.8), RG).status, UNK)  # 기준일 불명 경계
        self.assertEqual(evaluate_condition(c, Profile(business_age_years=3), RG).status, UNK)
        self.assertEqual(evaluate_condition(c, Profile(business_age_years=5), RG).status, UNSAT)

    def test_pre_founder(self):
        self.assertEqual(evaluate_condition(age_cond("예비창업자,3년미만"), Profile(pre_founder=True), RG).status, SAT)
        self.assertEqual(evaluate_condition(age_cond("3년미만"), Profile(pre_founder=True), RG).status, UNSAT)
        self.assertEqual(evaluate_condition(age_cond("예비창업자"), Profile(business_age_years=1), RG).status, UNSAT)

    def test_all_options_is_no_limit_c2(self):
        c = age_cond("예비창업자,1년미만,2년미만,3년미만,5년미만,7년미만,10년미만")
        r = evaluate_condition(c, Profile(business_age_years=15), RG)
        self.assertEqual((r.status, r.flags), (SAT, ["all_options"]))  # C-2 ②: 전부 나열 = 제한 없음
        self.assertEqual(evaluate_condition(c, Profile(business_age_years=4), RG).status, SAT)

    def test_unparseable_options_return_none(self):
        self.assertIsNone(parse_business_age_options("알수없음"))
        self.assertIsNone(parse_age_options("만 50세"))

    def test_missing_input_is_never_satisfied(self):
        for c in (age_cond("3년미만"), region_cond("REGION:1100000000")):
            self.assertEqual(evaluate_condition(c, Profile(), RG).status, UNK)


class NoticeTests(unittest.TestCase):
    def test_hard_fail_is_not_eligible(self):
        n = {"notice_id": "N", "conditions": [age_cond("3년미만")], "text_requirements": "unparsed"}
        self.assertEqual(evaluate_notice(n, Profile(business_age_years=9), RG)["verdict"], NOT_ELIGIBLE)

    def test_soft_fail_is_needs_check_not_not_eligible(self):
        n = {"notice_id": "N", "conditions": [region_cond("REGION:2600000000")], "text_requirements": "reviewed"}
        r = evaluate_notice(n, Profile(region="REGION:1100000000"), RG)
        self.assertEqual(r["verdict"], NEEDS_CHECK)
        self.assertIn("SOFT_CONDITION_UNSATISFIED", r["reasons"])

    def test_unparsed_text_requirements_never_eligible(self):
        n = {"notice_id": "N", "conditions": [age_cond("3년미만")], "text_requirements": "unparsed"}
        r = evaluate_notice(n, Profile(business_age_years=1), RG)
        self.assertEqual(r["structured"], "PASS")
        self.assertEqual(r["verdict"], NEEDS_CHECK)
        self.assertIn("REQ_UNPARSED", r["reasons"])

    def test_eligible_only_when_everything_passes_and_text_reviewed(self):
        n = {"notice_id": "N", "conditions": [age_cond("3년미만")], "text_requirements": "reviewed"}
        self.assertEqual(evaluate_notice(n, Profile(business_age_years=1), RG)["verdict"], ELIGIBLE)

    def test_reviewed_notice_without_any_requirements_is_not_eligible(self):
        n = {"notice_id": "SYN:EMPTY", "conditions": [], "text_requirements": "reviewed"}
        result = evaluate_notice(n, Profile(), RG)
        self.assertEqual(result["verdict"], NEEDS_CHECK)
        self.assertIn("GOLD_REQUIREMENTS_EMPTY", result["reasons"])


class RequirementLogicTests(unittest.TestCase):
    """평가기가 그래프와 같은 요건 단위(`requirement_groups`)로 AND/OR를 합친다."""

    def notice(self, *conds, text="reviewed"):
        return {"notice_id": "N", "conditions": list(conds), "text_requirements": text}

    def test_pre_founder_age_option_becomes_or_requirement(self):
        r = evaluate_notice(self.notice(region_cond("REGION:1100000000"), age_cond("예비창업자,3년미만")), Profile(pre_founder=True, region="REGION:1100000000"), RG)
        self.assertEqual([(q["req_id"], q["logic"]) for q in r["requirements"]], [("N#R1", "AND"), ("N#R2", "OR")])
        self.assertEqual(r["requirements"][1]["cond_ids"], ["c2", "N#C-pre_founder"])
        self.assertEqual(r["requirements"][1]["status"], SAT)
        self.assertEqual(r["verdict"], ELIGIBLE)  # 업력 조건이 불충족이어도 같은 OR 요건의 예비창업자가 충족하면 사유가 아니다

    def test_or_requirement_outcomes(self):
        n = self.notice(age_cond("예비창업자,3년미만"))
        cases = [(Profile(business_age_years=1), ELIGIBLE),             # 업력 충족
                 (Profile(business_age_years=9), NOT_ELIGIBLE),         # 업력 불충족, 업력이 있으니 예비창업자 아님
                 (Profile(pre_founder=False, business_age_years=9), NOT_ELIGIBLE),
                 (Profile(business_age_years=2.8), NEEDS_CHECK),        # 경계값 UNKNOWN OR 불충족 -> UNKNOWN
                 (Profile(), NEEDS_CHECK)]                              # 아무것도 모르면 UNKNOWN
        for prof, want in cases:
            self.assertEqual(evaluate_notice(n, prof, RG)["verdict"], want, prof)

    def test_age_without_pre_founder_option_stays_in_and_requirement(self):
        r = evaluate_notice(self.notice(age_cond("3년미만")), Profile(pre_founder=True), RG)
        self.assertEqual([q["logic"] for q in r["requirements"]], ["AND"])
        self.assertEqual(r["verdict"], NOT_ELIGIBLE)

    def test_combine_three_valued(self):
        from graphrag.evaluator import combine
        self.assertEqual(combine("AND", [SAT, UNK]), UNK)
        self.assertEqual(combine("AND", [UNK, UNSAT]), UNSAT)
        self.assertEqual(combine("OR", [UNSAT, UNK]), UNK)
        self.assertEqual(combine("OR", [UNK, SAT]), SAT)
        self.assertEqual(combine("OR", [UNSAT, UNSAT]), UNSAT)
        self.assertEqual(combine("NONE_OF", [SAT]), UNK)  # 규칙 없는 논리는 판정하지 않는다


def gold(gid, ctype, field, op, value, raw, unit=None, status="VERIFIED"):
    return {"gold_condition_id": gid, "condition_type": ctype, "category": field, "field": field, "applicability_scope": None,
            "operator": op, "value": value, "value_type": "NUMBER" if isinstance(value, (int, float)) else "STRING", "unit": unit,
            "reference_date": None, "reference_date_type": "UNKNOWN", "raw_text": raw, "source_field": "condition_texts.eligibility.text",
            "evidence_reference": {"start_char": 0, "end_char": len(raw)}, "source_completeness": "PARTIAL", "decision_possible": True,
            "review_status": status, "review_comment": None, "matched_candidate_ids": []}


def ref(gid):
    return {"node_type": "CONDITION_REF", "condition_id": gid}


class GoldBridgeTests(unittest.TestCase):
    """합성 검수 정답(실제 검수 결과 아님)으로 정답 -> 요건·조건 -> 평가기 연결을 확인한다."""

    NID = "BIZINFO:TEST"

    def write(self, root, conds, roots=None):
        import json
        d = root / "development"
        d.mkdir(parents=True)
        row = {"notice_id": self.NID, "gold_conditions": conds, "missed_condition_candidates": [], "reviewer": "합성", "reviewed_at": "2026-11-26T00:00:00Z",
               "adjudication_status": "REVIEWED_COMPLETE", "source_field": "condition_texts.eligibility.text", "whole_notice_conditions_complete": False}
        (d / "reviewed_condition_gold.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        logic = [{"notice_id": self.NID, "gold_logic_roots": roots}] if roots is not None else []
        (d / "reviewed_logic_gold.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in logic), encoding="utf-8")

    def notice(self, conds, roots=None):
        import tempfile
        from graphrag import gold_bridge
        with tempfile.TemporaryDirectory() as t:
            self.write(Path(t), conds, roots)
            g = gold_bridge.load(Path(t))
        n = {"notice_id": self.NID, "conditions": [], "text_requirements": "unparsed"}
        self.assertEqual(gold_bridge.attach([n], g), 1)
        return n

    def test_or_logic_and_partial_review_never_eligible(self):
        conds = [gold("GOLD:A", "ELIGIBILITY", "BUSINESS_AGE", "LT", 7, "업력 7년 미만", "YEAR"),
                 gold("GOLD:B", "ELIGIBILITY", "BUSINESS_LOCATION", "EQ", "대구", "대구")]
        n = self.notice(conds, [{"node_type": "LOGICAL_GROUP", "group_id": "g1", "operator": "OR", "children": [ref("GOLD:A"), ref("GOLD:B")],
                                 "review_status": "VERIFIED", "evidence": None}])
        self.assertEqual(n["text_requirements"], "partially_reviewed")
        r = evaluate_notice(n, Profile(business_age_years=10, region="REGION:2700000000"), RG)
        self.assertEqual(r["requirements"][0]["status"], SAT)  # 업력은 불충족이지만 대구라 OR 충족
        self.assertEqual(r["verdict"], NEEDS_CHECK)  # 발췌 검수라 ELIGIBLE을 풀지 않는다
        self.assertIn("REQ_UNPARSED", r["reasons"])

    def test_unsatisfied_gold_follows_attribute_strength_and_exclusion_negates(self):
        n = self.notice([gold("GOLD:A", "ELIGIBILITY", "BUSINESS_AGE", "LTE", 3, "창업 3년 이내", "YEAR"),
                         gold("GOLD:X", "EXCLUSION", "BUSINESS_LOCATION", "EQ", "서울특별시", "서울특별시")])
        self.assertEqual(n["gold_requirements"][0]["logic_basis"], "unresolved")  # 관계를 AND로 가정하지 않는다
        r = evaluate_notice(n, Profile(business_age_years=10, region=RG.find_by_name("성동구")[0]), RG)
        st = {c.cond_id: c.status for c in r["conditions"]}
        self.assertEqual(st, {"GOLD:A": UNSAT, "GOLD:X": UNSAT})  # 서울 소재 -> 제외 조건에 해당 -> 요건 불충족
        self.assertEqual(r["verdict"], NEEDS_CHECK)  # 복수 조건의 관계는 검수되지 않아 hard-fail하지 않는다
        self.assertEqual({c.cond_id: c.strength for c in r["conditions"]}, {"GOLD:A": "hard", "GOLD:X": "soft"})
        r2 = evaluate_notice(n, Profile(business_age_years=10, region=RG.find_by_name("성동구")[0]), RG, replace(DEFAULT_OPTIONS, d2_gold_strength="soft"))
        self.assertEqual(r2["verdict"], NEEDS_CHECK)
        self.assertIn("UNKNOWN_CONDITION", r2["reasons"])

    def test_applicant_type_exclusion_uses_existing_profile_field_and_negates_once(self):
        n = self.notice([gold("GOLD:X", "EXCLUSION", "APPLICANT_TYPE", "IN",
                              ["예비창업자", "개인사업자", "법인설립 예정 기업"],
                              "예비창업자, 개인사업자 및 법인설립 예정 기업은 신청 불가")])

        def status(applicant_type):
            return evaluate_notice(n, Profile(applicant_type=applicant_type), RG)["conditions"][0].status

        self.assertEqual(status("개인사업자"), UNSAT)
        self.assertEqual(status("법인기업"), SAT)
        self.assertEqual(status(None), UNK)

    def test_skips_unverified_preference_and_keeps_unsupported_unknown(self):
        n = self.notice([gold("GOLD:P", "PREFERENCE", "BUSINESS_TYPE", "EQ", "여성기업", "여성기업 우대"),
                         gold("GOLD:U", "ELIGIBILITY", "BUSINESS_AGE", "LT", 5, "5년 미만", "YEAR", status="NEEDS_REVIEW"),
                         gold("GOLD:R", "ELIGIBILITY", "REVENUE_FINANCIAL", "LT", 100, "매출 100억 미만", "억원"),
                         gold("GOLD:D", "ELIGIBILITY", "BUSINESS_LOCATION", "EQ", "동구", "동구")])
        ids = [c["cond_id"] for g in n["gold_requirements"] for c in g["conditions"]]
        self.assertEqual(ids, ["GOLD:R", "GOLD:D", "GOLD:U"])  # PREFERENCE는 제외, 미검수 필수는 UNKNOWN으로 추적
        r = evaluate_notice(n, Profile(region="REGION:2700000000"), RG)
        self.assertEqual({c.cond_id: c.status for c in r["conditions"]}, {"GOLD:R": UNK, "GOLD:D": UNK, "GOLD:U": UNK})  # 근거·변환 부족은 UNKNOWN

    def test_condition_shared_by_two_branches_is_listed_once(self):
        conds = [gold("GOLD:S", "ELIGIBILITY", "BUSINESS_TYPE", "EQ", "사회적기업", "사회적기업"),
                 gold("GOLD:F", "ELIGIBILITY", "FOR_PROFIT_STATUS", "EQ", "영리기업", "영리기업"),
                 gold("GOLD:N", "ELIGIBILITY", "FOR_PROFIT_STATUS", "EQ", "비영리사업자", "비영리사업자")]
        grp = lambda op, *kids: {"node_type": "LOGICAL_GROUP", "group_id": op, "operator": op, "review_status": "VERIFIED", "children": list(kids)}  # noqa: E731
        n = self.notice(conds, [grp("OR", grp("AND", ref("GOLD:F"), ref("GOLD:S")), grp("AND", ref("GOLD:N"), ref("GOLD:S")))])
        self.assertEqual([c["cond_id"] for c in n["gold_requirements"][0]["conditions"]], ["GOLD:F", "GOLD:S", "GOLD:N"])

    def test_social_economy_gold_is_certification(self):
        """결정 시트 1-2 ①(사용자 결정 2026-12-01, 팀 검토 전): 정답 v1.1이 기업 유형으로 적은 사회적경제 기업도 인증으로 묻는다."""
        n = self.notice([gold("GOLD:S", "ELIGIBILITY", "BUSINESS_TYPE", "IN", ["사회적기업", "예비사회적기업"], "(예비)사회적기업")])
        self.assertEqual(n["gold_requirements"][0]["conditions"][0]["attribute"], "certification")

        def st(**kw):
            return evaluate_notice(n, Profile(**kw), RG)["conditions"][0].status

        self.assertEqual(st(certifications=["예비사회적기업"]), SAT)
        self.assertEqual(st(business_types=["사회적기업"]), SAT)  # 예전에 기업 형태로 저장한 프로필
        self.assertEqual(st(certifications=["벤처기업"]), UNSAT)
        self.assertEqual(st(business_types=["협동조합"]), UNK)  # 인증은 입력하지 않음
        m = self.notice([gold("GOLD:Y", "ELIGIBILITY", "BUSINESS_TYPE", "EQ", "예비사회적기업", "예비사회적기업")])
        self.assertEqual(evaluate_notice(m, Profile(certifications=["사회적기업"]), RG)["conditions"][0].status, UNSAT)  # 이름이 같아야 한다

    def test_g2_judgeable_attributes(self):
        """G-2(사용자 결정 2026-12-01, 팀 검토 전): 기업 형태·인증·근로자 수·매출·신청자 나이 범위·제외 지역."""
        n = self.notice([gold("GOLD:T", "ELIGIBILITY", "BUSINESS_TYPE", "EQ", "협동조합", "협동조합"),
                         gold("GOLD:C", "ELIGIBILITY", "CERTIFICATION", "EQ", "기업부설연구소 인정서", "연구소 인정서 보유"),
                         gold("GOLD:E", "ELIGIBILITY", "EMPLOYEE_COUNT", "GTE", 5, "5인 이상", "PERSON"),
                         gold("GOLD:V", "ELIGIBILITY", "REVENUE", "GTE", 3, "매출 3억 이상", "억원"),
                         gold("GOLD:A", "ELIGIBILITY", "APPLICANT_AGE", "BETWEEN", [19, 39], "19~39세", "YEAR"),
                         gold("GOLD:X", "ELIGIBILITY", "BUSINESS_LOCATION", "NOT_IN", ["서울특별시"], "서울 제외")])
        seoul, busan = RG.find_by_name("성동구")[0], RG.find_by_name("해운대구")[0]

        def st(**kw):
            return {c.cond_id: c.status for c in evaluate_notice(n, Profile(**kw), RG)["conditions"]}

        self.assertEqual(st(business_types=["사회적협동조합"], certifications=["기업부설연구소"], employees=10, revenue_krw=4e8, founder_age=30, region=busan),
                         {"GOLD:T": SAT, "GOLD:C": SAT, "GOLD:E": SAT, "GOLD:V": SAT, "GOLD:A": SAT, "GOLD:X": SAT})
        self.assertEqual(st(business_types=[], certifications=[], employees=3, revenue_krw=2e8, founder_age=40, region=seoul),
                         {"GOLD:T": UNSAT, "GOLD:C": UNSAT, "GOLD:E": UNSAT, "GOLD:V": UNSAT, "GOLD:A": UNSAT, "GOLD:X": UNSAT})
        self.assertEqual(set(st().values()), {UNK})  # 입력하지 않으면 모두 모름

    def test_no_reviewed_gold_changes_nothing(self):
        from graphrag import gold_bridge
        self.assertEqual(gold_bridge.load(Path("does-not-exist")), {})


class OrganizationDedupTests(unittest.TestCase):
    """기관 이름 정규화(2026-12-02 정규화 점검 P1). 띄어쓰기·법인 표기만 다른 이름은 한 기관이다."""

    def test_key_ignores_spacing_and_corporate_marks_only(self):
        from graphrag.build import org_key
        same = ["주식회사 리벤처스", "(주)리벤처스", "㈜리벤처스", "리벤처스", "리벤처스 주식회사", "리벤처스(주)"]
        self.assertEqual({org_key(n) for n in same}, {"리벤처스"})
        self.assertEqual(org_key("광운대학교 산학협력단"), org_key("광운대학교산학협력단"))
        self.assertEqual(org_key("DDM 청년창업센터 유니콘"), org_key("DDM청년창업센터 유니콘"))
        self.assertNotEqual(org_key("중소벤처기업부"), org_key("중기부"))  # 약칭은 묶지 않는다
        self.assertNotEqual(org_key("서울산업진흥원"), org_key("서울산업진흥원 본부"))

    def test_duplicate_notices_same_portal(self):
        """같은 포털·기관·마감일에 제목이 띄어쓰기만 다른 모집 중 공고는 하나만 목록에(2026-12-03). 마감·다른 기관·다른 마감일은 그대로."""
        from graphrag.duplicates import duplicate_of
        from graphrag.orgs import org_key

        def n(i, title, org="고용노동부", dl=None, src="BIZINFO", open_=True, gold=False):
            return {"notice_id": f"{src}:PBLN_{i:015d}", "title": title, "org": org, "deadline": dl, "source": src, "open": open_,
                    **({"gold_requirements": [1]} if gold else {})}
        ns = [n(119137, "2026년 청년일자리 도약장려금 참여기업 모집 공고"), n(119490, "2026년 청년일자리도약장려금 참여기업 모집 공고"),
              n(1, "A 모집"), n(2, "A 모집", open_=False), n(3, "B 모집", org="서울시"), n(4, "B 모집", org="부산시"),
              n(5, "C 모집", dl="2026-12-01"), n(6, "C 모집", dl="2026-12-31"), n(7, "D 모집", gold=True), n(8, "D 모집")]
        d = duplicate_of(ns, lambda x: x["open"], org_key)
        self.assertEqual(d, {"BIZINFO:PBLN_000000000119137": "BIZINFO:PBLN_000000000119490",  # 늦게 올린 것을 남긴다
                             "BIZINFO:PBLN_000000000000008": "BIZINFO:PBLN_000000000000007"})  # 검수 요건이 있는 쪽을 남긴다

    def test_index_preserves_unverified_prefix_names(self):
        """길이와 빈도는 동일 기관의 증거가 아니므로 추측으로 병합하지 않는다."""
        from graphrag.build import org_index
        idx = org_index(["한국관광공사"] * 3 + ["한국관광공"] + ["메이커스쿨 도봉", "메이커스쿨 도"]
                        + ["경기테크노파크", "경남테크노파크"] + ["KT&G 상상플래닛 운영"] * 4 + ["KT&G 상상플래닛 운영팀"])
        self.assertNotEqual(idx["한국관광공"]["org_id"], idx["한국관광공사"]["org_id"])
        self.assertNotEqual(idx["메이커스쿨 도"]["org_id"], idx["메이커스쿨 도봉"]["org_id"])
        self.assertNotEqual(idx["경기테크노파크"]["org_id"], idx["경남테크노파크"]["org_id"])
        self.assertNotEqual(idx["KT&G 상상플래닛 운영"]["org_id"], idx["KT&G 상상플래닛 운영팀"]["org_id"])
        self.assertEqual(org_index(["인천", "인천시"])["인천"]["name"], "인천")  # 4자 미만은 안 한다

    def test_key_official_abbreviations(self):
        """ORG-1(2026-12-03): 괄호 속 영문 약칭은 빼고, 이름 전체가 공식 약칭이면 정식 이름(표에 있는 것만)."""
        from graphrag.build import org_key
        self.assertNotEqual(org_key("서울경제진흥원(SBA)"), org_key("서울경제진흥원"))  # 현재 사전에 없는 약칭은 보존
        self.assertEqual(org_key("한국과학기술연구원(KIST)"), org_key("한국과학기술연구원"))
        self.assertEqual(org_key("KOTRA"), org_key("대한무역투자진흥공사"))
        self.assertEqual(org_key("KISED"), org_key("창업진흥원"))
        self.assertNotEqual(org_key("TBC"), org_key("대구테크노파크"))  # 표에 없는 약칭은 추측하지 않는다
        self.assertEqual(org_key("(서울)RISE사업단"), "(서울)rise사업단")  # 한글 괄호는 그대로

    def test_key_ignores_foundation_and_association_marks(self):
        """ORG-1(2026-12-03): (재)·재단법인·(사)·사단법인·㈔ 표기만 다른 이름도 한 기관. 직함은 여기서 떼지 않는다(전처리 몫)."""
        from graphrag.build import org_key
        same = ["서울경제진흥원", "(재)서울경제진흥원", "재단법인 서울경제진흥원", "재단법인서울경제진흥원"]
        self.assertEqual({org_key(n) for n in same}, {"서울경제진흥원"})
        self.assertEqual(org_key("(사)한국무역협회"), org_key("사단법인 한국무역협회"))
        self.assertEqual(org_key("㈔한국무역협회"), org_key("한국무역협회"))
        self.assertNotEqual(org_key("중소벤처기업부 장관"), org_key("중소벤처기업부"))

    def test_index_keeps_old_id_for_single_spelling_and_most_used_spelling(self):
        import hashlib

        from graphrag.build import org_index

        def old_id(name):  # 예전 규칙(원문 이름 해시)
            return f"ORG:{hashlib.sha1(name.encode()).hexdigest()[:12]}"

        names = ["씨엔티테크(주)"] * 3 + ["씨엔티테크", " 씨엔티테크 주식회사 "] + ["한국창업진흥원"]
        idx = org_index(names + [None, ""])
        self.assertEqual(idx["한국창업진흥원"], {"org_id": old_id("한국창업진흥원"), "name": "한국창업진흥원", "aliases": []})
        cnt = idx["씨엔티테크"]
        self.assertEqual(cnt["name"], "씨엔티테크(주)")  # 가장 많이 쓰인 표기
        self.assertEqual(cnt["org_id"], old_id("씨엔티테크(주)"))  # 남는 노드는 기존 노드 중 하나
        self.assertEqual(cnt["aliases"], ["씨엔티테크", "씨엔티테크 주식회사"])
        self.assertIs(idx["씨엔티테크 주식회사"], cnt)
        tie = org_index(["주식회사 유디임팩트", "유디임팩트"])
        self.assertEqual(tie["유디임팩트"]["name"], "유디임팩트")  # 같은 횟수면 짧은 표기


class ConceptAliasTests(unittest.TestCase):
    """별칭 사전(data/ref/concept_aliases_v0.1.json)과 검수 조건 ABOUT 연결. 판정은 바꾸지 않는다."""

    def test_resolve_normalizes_spacing_and_dots_only(self):
        from graphrag.concept_aliases import resolve, resolve_all
        self.assertEqual(resolve("소상공인 확인"), "CERTIFICATION:소상공인확인")
        self.assertEqual(resolve("사회적 기업"), "CERTIFICATION:사회적기업")  # term_standard 별칭
        self.assertEqual(resolve("바이오ㆍ헬스"), "INDUSTRY:바이오·헬스")  # 가운뎃점 변이
        self.assertIsNone(resolve("전문·과학·기술 서비스업 등"))  # 열린 목록 전체를 단일 개념으로 확정하지 않는다
        self.assertIsNone(resolve("인증"))  # 일반 단어는 개념이 아니다
        self.assertIsNone(resolve("기타 시스템 또는 첨단 산업"))  # 열린 목록
        self.assertIsNone(resolve("벤처"))  # 부분 일치는 하지 않는다
        self.assertEqual(resolve_all(["중소기업", "스타트업", "중소기업"]), (["APPLICANT_TYPE:중소기업"], ["스타트업"]))

    def test_new_concepts_are_unreviewed_and_unique(self):
        from graphrag import concepts_laws
        nodes, _, _ = concepts_laws.concepts()
        ids = [n["concept_id"] for n in nodes]
        self.assertEqual(len(ids), len(set(ids)))
        ind = [n for n in nodes if n["scheme"] == "INDUSTRY"]
        self.assertEqual({n["ksic_section"] for n in ind if n["group"] == "KSIC_SECTION"}, {"C", "M"})
        self.assertTrue(all(n["reviewed"] is False for n in ind))
        self.assertIn("CERTIFICATION:기업부설연구소", ids)

    def test_gold_about_links_region_not_in_and_business_type(self):
        from graphrag import build
        region = {"attribute": "region", "value": {"unsupported": True}, "raw_value": ["서울특별시", "상주올래 입주공간"]}
        ids, missing = build.gold_about(region)
        self.assertEqual(ids, ["REGION:1100000000"])
        self.assertEqual(missing, ["상주올래 입주공간"])
        bt = {"attribute": "business_type", "value": {"labels": ["사회적기업", "예비사회적기업"]}, "raw_value": ["사회적기업", "예비사회적기업"]}
        self.assertEqual(build.gold_about(bt), (["CERTIFICATION:사회적기업"], ["예비사회적기업"]))
        self.assertEqual(build.gold_about({"attribute": "revenue", "value": {"unsupported": True}, "raw_value": 3}), ([], []))


class SmeRuleTests(unittest.TestCase):
    """중소기업 판정 기준 초안: 별표 1·3을 수집 원문에서 행으로 풀었는지, 판정이 3값 원칙을 지키는지."""

    @classmethod
    def setUpClass(cls):
        from graphrag import definition_rules as D
        cls.D = D
        cls.rule = D.sme_rule()

    def test_appendix_rows_match_source(self):
        size, small = self.rule["size_table"], self.rule["small_table"]
        self.assertEqual((len(size), len(small)), (44, 43))
        self.assertEqual([r["no"] for r in size], list(range(1, 45)))
        lim = {r["ksic"]: r["max_avg_sales_eok"] for r in size}
        self.assertEqual((lim["C17"], lim["C14"], lim["F"], lim["J"], lim["C11"], lim["M"], lim["I"], lim["N76"]), (1800, 1500, 1200, 1000, 800, 600, 400, 400))
        self.assertEqual({r["ksic"]: r["max_avg_sales_eok"] for r in small}["G"], 60)
        raw = self.D.appendix("0001")["text"]
        for r in size:  # 행마다 업종 번호와 분류기호가 원문에 있다
            self.assertIn(f"{r['no']}. ", raw)
            self.assertIn(r["ksic"], raw)

    def test_industry_matching_prefers_specific_code(self):
        m = self.D.match_industry
        self.assertEqual([r["no"] for r in m(self.rule["size_table"], "E3600")], [25])  # 수도업
        self.assertEqual([r["no"] for r in m(self.rule["size_table"], "E3700")], [33])  # 수도업 제외 E
        self.assertEqual([r["no"] for r in m(self.rule["size_table"], "N7610")], [43])  # 임대업
        self.assertEqual([r["no"] for r in m(self.rule["size_table"], "J5821")], [27])
        self.assertEqual(m(self.rule["size_table"], "O8411"), [])  # 공공행정: 별표에 없음

    def test_evaluate_three_values(self):
        ev = lambda **f: self.D.evaluate_sme(self.rule, f)["status"]
        base = dict(main_industry_ksic="J5821", total_assets_eok=100, independence_ok=True, disclosure_group_member=False)
        self.assertEqual(ev(avg_sales_eok=1000, **base), UNK)  # E-2 ②: 기준 1,000억원의 ±5% 안은 확인 필요
        self.assertEqual(ev(avg_sales_eok=1060, **base), UNSAT)
        self.assertEqual(ev(avg_sales_eok=940, **base), SAT)
        exact = lambda **f: self.D.evaluate_sme(self.rule, f, sales_margin=0)["status"]
        self.assertEqual(exact(avg_sales_eok=1000, **base), SAT)  # 경계 포함("이하")
        self.assertEqual(exact(avg_sales_eok=1000.5, **base), UNSAT)
        self.assertEqual(ev(avg_sales_eok=50), UNK)  # 자산·독립성 등 미입력은 충족으로 보지 않는다
        self.assertEqual(ev(avg_sales_eok=50, **{**base, "total_assets_eok": 5000}), UNSAT)  # 5천억원 미만
        self.assertEqual(ev(avg_sales_eok=50, **{**base, "disclosure_group_member": True}), UNSAT)
        self.assertEqual(ev(avg_sales_eok=5000, in_grace_period=True, **base), UNK)  # 유예기간은 제외 사유 확인 전까지 UNKNOWN
        self.assertEqual(ev(avg_sales_eok=10, **{**base, "main_industry_ksic": "C31202"}), UNK)  # 비고 2: 코드 일부만 기준이 다름
        self.assertEqual(ev(avg_sales_eok=1400, **{**base, "main_industry_ksic": "C30393"}), SAT)  # 비고 2: 1,500억원


class SmeEngineTests(unittest.TestCase):
    """검수 정답의 기업 유형 조건(중소기업)을 판정 기준 파일(definition_rules.json)로 평가한다."""

    NID, write, notice = GoldBridgeTests.NID, GoldBridgeTests.write, GoldBridgeTests.notice

    FACTS = dict(main_industry_ksic="J5821", avg_sales_eok=50, total_assets_eok=100, independence_ok=True, disclosure_group_member=False)

    def status(self, value, prof, ctype="ELIGIBILITY"):
        n = self.notice([gold("GOLD:S", ctype, "BUSINESS_TYPE", "EQ" if isinstance(value, str) else "IN", value, "중소기업")])
        r = evaluate_notice(n, prof, RG)
        return r["conditions"][0], r

    def test_sme_condition_uses_rule_and_stays_soft(self):
        c, _ = self.status("중소기업", Profile(sme_facts=self.FACTS))
        self.assertEqual(c.status, SAT)
        self.assertIn("draft_rule", c.flags)
        c, r = self.status("중소기업", Profile(sme_facts={**self.FACTS, "total_assets_eok": 6000}))
        self.assertEqual(c.status, UNSAT)
        self.assertEqual(r["verdict"], NEEDS_CHECK)  # 검수 조건은 soft라 NOT_ELIGIBLE이 아니다
        self.assertEqual(self.status("중소기업", Profile())[0].status, UNK)  # 입력 없음은 충족이 아니다
        self.assertEqual(self.status("중소기업", Profile(sme_facts={"avg_sales_eok": 50}))[0].status, UNK)

    def test_other_types_and_mixed_lists_stay_unknown(self):
        self.assertEqual(self.status("소상공인", Profile(sme_facts=self.FACTS))[0].status, UNK)  # 판정 기준 없음
        big = Profile(sme_facts={**self.FACTS, "total_assets_eok": 6000})
        self.assertEqual(self.status(["중소기업", "중견기업"], big)[0].status, UNK)  # 중견기업일 수 있다
        self.assertEqual(self.status(["중소기업", "중견기업"], Profile(sme_facts=self.FACTS))[0].status, SAT)
        self.assertEqual(self.status("중소기업", big, ctype="EXCLUSION")[0].status, SAT)  # 제외 조건: 중소기업이 아니면 충족


class RuleOptionTests(unittest.TestCase):
    """팀 결정 전 선택지 스위치(RuleOptions). 기본값은 지금 동작이고, 선택지마다 결정 시트대로 바뀌는지 본다."""

    def ev(self, notice, prof, **opt):
        from dataclasses import replace
        from graphrag.evaluator import DEFAULT_OPTIONS
        return evaluate_notice(notice, prof, RG, replace(DEFAULT_OPTIONS, **opt))

    def n(self, *conds, source="KSTARTUP"):
        return {"notice_id": "N", "source": source, "conditions": list(conds), "text_requirements": "reviewed"}

    def test_c1_pre_founder_without_option(self):
        n = self.n(age_cond("1년미만,3년미만"))
        self.assertEqual(self.ev(n, Profile(pre_founder=True))["verdict"], NOT_ELIGIBLE)
        self.assertEqual(self.ev(n, Profile(pre_founder=True), c1_pre_founder_not_in_options="unknown")["verdict"], NEEDS_CHECK)

    def test_c2_all_business_age_options(self):
        n = self.n(age_cond("예비창업자,1년미만,2년미만,3년미만,5년미만,7년미만,10년미만"))
        self.assertEqual(self.ev(n, Profile(business_age_years=20))["verdict"], ELIGIBLE)  # C-2 ② 기본값
        self.assertEqual(self.ev(n, Profile(business_age_years=20), c2_business_age_all_options="unknown")["conditions"][0].status, UNK)
        r = self.ev(n, Profile(business_age_years=20), c2_business_age_all_options="drop")
        self.assertEqual(r["n_conditions"], 0)

    def test_c3_c4_all_options(self):
        from graphrag.evaluator import parse_age_options, parse_applicant_options
        age = {"cond_id": "a", "attribute": "founder_age", "strength": "soft",
               "value": {"ranges": parse_age_options("만 20세 미만,만 20세 이상 ~ 만 39세 이하,만 40세 이상")}}
        app = {"cond_id": "b", "attribute": "applicant_type", "strength": "soft",
               "value": {"options": parse_applicant_options("청소년,대학생,일반인,대학,연구기관,일반기업,1인 창조기업")}}
        prof = Profile(founder_age=30, applicant_type="일반인")
        self.assertEqual([c.status for c in self.ev(self.n(age, app), prof)["conditions"]], [SAT, SAT])
        self.assertEqual(self.ev(self.n(age), prof, c3_age_all_options="unknown")["conditions"][0].status, UNK)
        r = self.ev(self.n(app), prof, c4_applicant_all_options="flag")["conditions"][0]
        self.assertEqual((r.status, r.flags), (SAT, ["all_options"]))
        self.assertEqual(self.ev(self.n(app), prof, c4_applicant_all_options="unknown")["conditions"][0].status, UNK)

    def test_c6_a1_region_by_source(self):
        busan = region_cond("REGION:2600000000")
        seoul = Profile(region="REGION:1100000000")
        self.assertEqual(self.ev(self.n(busan, source="BIZINFO"), seoul)["verdict"], ELIGIBLE)  # C-6 ② 기본값: 소관 기관 시도는 조건 아님
        self.assertEqual(self.ev(self.n(busan, source="BIZINFO"), seoul, c6_bizinfo_org_region="soft")["verdict"], NEEDS_CHECK)
        self.assertEqual(self.ev(self.n(busan, source="KSTARTUP"), seoul)["verdict"], NEEDS_CHECK)
        self.assertEqual(self.ev(self.n(busan), seoul, a1_kstartup_region="hard")["verdict"], NOT_ELIGIBLE)
        self.assertEqual(self.ev(self.n(busan, source="BIZINFO"), seoul, a1_kstartup_region="hard", c6_bizinfo_org_region="soft")["verdict"], NEEDS_CHECK)

    def test_a3_and_a6(self):
        n = self.n(age_cond("예비창업자,1년미만,3년미만"))
        self.assertEqual(self.ev(n, Profile(business_age_years=8))["verdict"], NOT_ELIGIBLE)
        self.assertEqual(self.ev(n, Profile(business_age_years=8), a3_pre_founder_missing_with_age="unknown")["verdict"], NEEDS_CHECK)
        g = self.n(region_cond("REGION_GROUP:GYEONGSANG"))  # 아직 검수하지 않은 묶음
        south = Profile(region="REGION:2600000000")
        self.assertEqual(self.ev(g, south)["conditions"][0].status, UNK)  # A-6 ② 기본값
        self.assertEqual(self.ev(g, south, a6_unreviewed_group="flag")["conditions"][0].status, SAT)

    def test_option_choices_cover_defaults(self):
        from dataclasses import fields
        from graphrag.evaluator import DEFAULT_OPTIONS, OPTION_CHOICES
        self.assertEqual({f.name for f in fields(DEFAULT_OPTIONS)}, set(OPTION_CHOICES))
        for f, choices in OPTION_CHOICES.items():
            self.assertEqual(getattr(DEFAULT_OPTIONS, f), choices[0])  # 첫 선택지가 기본값(2026-11-27 결정)


class SmeHierarchyTests(unittest.TestCase):
    """G-3(2026-12-02 실험): 기업 규모 계층 중소기업 ⊃ 소기업·중기업, 소기업 ⊃ 소상공인. 기본은 꺼져 있다."""

    ON = replace(DEFAULT_OPTIONS, g3_sme_hierarchy="on")
    BIG = dict(SmeEngineTests.FACTS, total_assets_eok=6000)  # 자산 5천억 이상 → 중소기업 아님

    def st(self, labels, prof, opts=None):
        from graphrag.evaluator import _business_type
        return _business_type(labels, prof, opts or self.ON)[0]

    def test_default_off_keeps_old_behavior(self):
        self.assertEqual(DEFAULT_OPTIONS.g3_sme_hierarchy, "off")
        # 예전 규칙: 중ㆍ소기업(중기업+소기업)은 중소기업확인서가 있어도 모름, 사업 형태를 '해당 없음'으로 입력하면 불충족
        self.assertEqual(self.st(["중기업", "소기업"], Profile(sme_status="certified"), DEFAULT_OPTIONS), UNK)
        self.assertEqual(self.st(["중기업", "소기업"], Profile(sme_status="certified", business_types=[]), DEFAULT_OPTIONS), UNSAT)

    def test_mid_and_small_together_is_sme(self):
        self.assertEqual(self.st(["중기업", "소기업"], Profile(sme_status="certified")), SAT)
        self.assertEqual(self.st(["중기업", "소기업"], Profile(sme_status="certified", business_types=[])), SAT)
        self.assertEqual(self.st(["중기업", "소기업"], Profile()), UNK)
        self.assertEqual(self.st(["중기업", "소기업"], Profile(sme_facts=self.BIG)), UNSAT)

    def test_declared_types_do_not_climb_hierarchy(self):
        # 사용자가 고른 사업 형태로는 계층 추론을 하지 않는다(사용자 결정 2026-12-02)
        p = Profile(business_types=["소상공인"])
        self.assertEqual(self.st(["중소기업"], p), UNK)
        self.assertEqual(self.st(["소기업"], p), UNK)
        self.assertEqual(self.st(["소상공인"], p), SAT)  # 같은 유형은 예전처럼 충족
        self.assertEqual(self.st(["중소기업"], Profile(business_types=["중견기업"])), UNK)

    def test_rule_not_sme_rules_out_children(self):
        p = Profile(sme_facts=self.BIG)  # 상세 입력으로 판정한 중소기업 아님
        for x in ("중소기업", "소기업", "중기업", "소상공인"):
            self.assertEqual(self.st([x], p), UNSAT, x)
        self.assertEqual(self.st(["중소기업", "중견기업"], p), UNK)  # 중견기업일 수 있다(예전과 같음)

    def test_sme_known_but_size_unknown(self):
        p = Profile(sme_status="certified")
        self.assertEqual(self.st(["중소기업"], p), SAT)
        self.assertEqual(self.st(["소기업"], p), UNK)
        self.assertEqual(self.st(["소상공인"], p), UNK)
        self.assertEqual(self.st(["소상공인"], Profile(sme_status="certified", business_types=["협동조합"])), UNSAT)  # 선택지에 있는데 안 골랐다(예전과 같음)
        self.assertEqual(self.st(["소기업"], Profile(sme_status="certified", business_types=["협동조합"])), UNK)  # 선택지에 없는 유형은 거르지 않는다


class MeetingDecisionTests(unittest.TestCase):
    """2026-11-27 팀 회의 결정(`docs/meetings/MEETING_판정규칙_결정시트_2026-11-27.md`)을 반영한 동작."""

    TODAY = date(2026, 11, 24)

    def kst(self, *conds, deadline="2026-12-31"):
        return {"notice_id": "N", "source": "KSTARTUP", "conditions": list(conds), "text_requirements": "reviewed", "deadline": deadline}

    def ev(self, notice, prof):
        return evaluate_notice(notice, prof, RG, today=self.TODAY)

    def test_a5_several_applicant_types_any_match(self):
        from graphrag.evaluator import parse_applicant_options
        app = {"cond_id": "b", "attribute": "applicant_type", "strength": "soft", "value": {"options": parse_applicant_options("일반기업")}}
        self.assertEqual(self.ev(self.kst(app), Profile(applicant_type="1인 창조기업"))["conditions"][0].status, UNSAT)
        r = self.ev(self.kst(app), Profile(applicant_type=["1인 창조기업", "일반기업"]))["conditions"][0]
        self.assertEqual((r.status, r.reason), (SAT, "일반기업 허용"))
        self.assertEqual(self.ev(self.kst(app), Profile(applicant_type=[]))["conditions"][0].status, UNK)

    def test_a2_business_start_date_uses_reference_dates(self):
        c = age_cond("1년미만,3년미만")  # 3년 미만, hard
        self.assertEqual(self.ev(self.kst(c), Profile(business_start_date="2024-06-01"))["verdict"], ELIGIBLE)  # 두 기준일 모두 3년 미만
        r = self.ev(self.kst(c), Profile(business_start_date="2023-12-10"))  # 3년이 되는 날 2026-12-10이 오늘과 마감일 사이
        self.assertEqual((r["conditions"][0].status, r["reference_dates"]), (UNK, ["2026-11-24", "2026-12-31"]))
        self.assertEqual(self.ev(self.kst(c, deadline="2026-12-01"), Profile(business_start_date="2023-12-10"))["verdict"], ELIGIBLE)
        self.assertEqual(self.ev(self.kst(c), Profile(business_start_date="2020-01-01"))["verdict"], NOT_ELIGIBLE)
        # 연수만 넣으면 지금처럼 ±0.5년 경계는 UNKNOWN
        self.assertEqual(self.ev(self.kst(c), Profile(business_age_years=2.8))["conditions"][0].status, UNK)

    def test_a4_birth_date_full_age(self):
        age = {"cond_id": "a", "attribute": "founder_age", "strength": "soft", "value": {"ranges": parse_age_options("만 20세 이상 ~ 만 39세 이하")}}
        self.assertEqual(self.ev(self.kst(age), Profile(birth_date="1990-01-01"))["conditions"][0].status, SAT)
        self.assertEqual(self.ev(self.kst(age), Profile(birth_date="1986-12-01"))["conditions"][0].status, UNK)  # 오늘 39세, 마감일 40세
        self.assertEqual(self.ev(self.kst(age), Profile(birth_date="1980-01-01"))["conditions"][0].status, UNSAT)

    def test_e5_certificate_and_expected(self):
        sme = GoldBridgeTests()
        n = sme.notice([gold("GOLD:S", "ELIGIBILITY", "BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
        st = lambda p: evaluate_notice(n, p, RG)["conditions"][0]
        self.assertEqual(st(Profile(sme_status="certified")).status, SAT)
        r = st(Profile(sme_status="expected"))
        self.assertEqual((r.status, r.flags), (UNK, ["gold", "sme_expected"]))
        self.assertEqual(st(Profile(sme_status="expected", sme_facts=SmeEngineTests.FACTS)).status, SAT)  # 상세 입력이 있으면 그대로 판정
        self.assertEqual(st(Profile()).status, UNK)

    def test_e5_certificate_validity(self):
        # 중소기업 기준은 해마다 바뀌어 확인서에 유효기간이 있다(사용자 결정 2026-12-03, 팀 검토 전)
        sme = GoldBridgeTests()
        n = sme.notice([gold("GOLD:S", "ELIGIBILITY", "BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
        n["deadline"] = "2026-12-31"
        st = lambda p: evaluate_notice(n, p, RG, today=self.TODAY)["conditions"][0]
        self.assertEqual(st(Profile(sme_status="certified", sme_cert_valid_until="2027-03-31")).status, SAT)
        r = st(Profile(sme_status="certified", sme_cert_valid_until="2026-12-10"))  # 오늘과 마감일 사이에 끝남
        self.assertEqual((r.status, r.flags), (UNK, ["gold", "sme_cert_expiring"]))
        r = st(Profile(sme_status="certified", sme_cert_valid_until="2026-03-31"))  # 이미 끝남 → 확인서 없음과 같다
        self.assertEqual((r.status, r.flags), (UNK, ["gold", "sme_cert_expired"]))
        self.assertIn("유효기간", r.reason)
        self.assertEqual(st(Profile(sme_status="certified", sme_cert_valid_until="2026-03-31", sme_facts=SmeEngineTests.FACTS)).status, SAT)

    def test_unscoped_body_does_not_override_structured_field(self):
        sme = GoldBridgeTests()
        n = sme.notice([gold("GOLD:A", "ELIGIBILITY", "BUSINESS_AGE", "LT", 7, "업력 7년 미만", "YEAR")])
        n.update(source="KSTARTUP", conditions=[age_cond("1년미만,3년미만")])
        r = evaluate_notice(n, Profile(business_age_years=5), RG)
        # Former approved attribute-only priority conflicts with 1-4A R7.
        # Without matching object/track/applicability scope, retain the API condition.
        self.assertEqual(r["overridden_by_body"], [])
        self.assertIn("c2", [c.cond_id for c in r["conditions"]])
        self.assertEqual(r["verdict"], NOT_ELIGIBLE)
        off = evaluate_notice(n, Profile(business_age_years=5), RG, replace(DEFAULT_OPTIONS, body_priority="off", g1_kstartup_age_unreviewed="hard"))
        self.assertEqual(off["verdict"], NOT_ELIGIBLE)

    def test_g1_unreviewed_kstartup_age_is_soft(self):
        """G-1(사용자 결정 2026-12-01, 팀 검토 전): 본문 검수 전 K-Startup API 업력 불충족은 '불가'가 아니라 '확인 필요'."""
        from graphrag.text_guard import age_mismatch_hit
        self.assertEqual(age_mismatch_hit("7년미만", "예비창업자 또는 창업 7년 미만의 기업"), "예비창업자")
        self.assertEqual(age_mismatch_hit("2년미만,7년미만", "- 업력 만 1년 이상"), "업력 만 1년 이상")
        self.assertIsNone(age_mismatch_hit("7년미만,10년미만", "창업 7년 이내 법인기업\n※ 예비창업자, 개인사업자 및 법인설립 예정 기업은 신청 불가"))
        self.assertEqual(age_mismatch_hit("7년미만", "예비창업자 및 신규 기업은 본사업 지원 불가(준비 과정 지원 가능)"), "예비창업자")
        self.assertEqual(age_mismatch_hit("7년미만", "예비창업자 신청 가능, 단 체납자는 신청 불가"), "예비창업자")
        self.assertEqual(age_mismatch_hit("3년미만", "창업 10년 이내 기업"), "창업 10년 이내")
        self.assertIsNone(age_mismatch_hit("예비창업자,3년미만", "예비창업자 또는 창업 3년 이내 기업"))  # 선택지와 맞으면 없음
        self.assertIsNone(age_mismatch_hit("3년미만", "예비창업자 제외"))
        plain = {"notice_id": "KSTARTUP:1", "source": "KSTARTUP", "text_requirements": "unparsed", "conditions": [age_cond("1년미만,3년미만")]}
        # 조건부 soft(기본): 본문 업력 문구가 선택지와 어긋날 때만 soft
        self.assertEqual(evaluate_notice(plain, Profile(business_age_years=5, pre_founder=False), RG)["verdict"], NOT_ELIGIBLE)
        allsoft = evaluate_notice(plain, Profile(business_age_years=5, pre_founder=False), RG, replace(DEFAULT_OPTIONS, g1_kstartup_age_unreviewed="soft"))
        self.assertEqual(allsoft["verdict"], NEEDS_CHECK)
        n = {**plain, "age_mismatch": "창업 7년 이내"}
        r = evaluate_notice(n, Profile(business_age_years=5, pre_founder=False), RG)
        self.assertEqual(r["verdict"], NEEDS_CHECK)
        self.assertIn("SOFT_CONDITION_UNSATISFIED", r["reasons"])
        hard = evaluate_notice(n, Profile(business_age_years=5, pre_founder=False), RG, replace(DEFAULT_OPTIONS, g1_kstartup_age_unreviewed="hard"))
        self.assertEqual(hard["verdict"], NOT_ELIGIBLE)
        done = evaluate_notice({**n, "text_requirements": "reviewed"}, Profile(business_age_years=5, pre_founder=False), RG)
        self.assertEqual(done["verdict"], NOT_ELIGIBLE)  # 공고 전체 검수가 끝났으면 API 업력도 그대로 hard
        biz = evaluate_notice({**n, "notice_id": "BIZINFO:1", "source": "BIZINFO"}, Profile(business_age_years=5, pre_founder=False), RG)
        self.assertEqual(biz["verdict"], NOT_ELIGIBLE)  # 기업마당은 바꾸지 않는다

    def test_c5_structured_and_is_explicit(self):
        from graphrag.condition_schema import requirement_groups
        groups = requirement_groups("N", [region_cond("REGION:1100000000"), age_cond("1년미만")])
        self.assertEqual([(g[0], g[2]) for g in groups], [("N#R1", "explicit")])

    def test_b1_general_company_concept(self):
        from graphrag import concepts_laws
        nodes, _, by_label = concepts_laws.concepts()
        self.assertEqual(by_label["일반기업"], "APPLICANT_TYPE:일반기업")
        self.assertNotIn("APPLICANT_TYPE:일반기업", {e["from"] for e in concepts_laws.concepts()[1] if e["type"] == "IS_A"})  # 중소기업 하위 아님

    def test_b5_support_field_mapping(self):
        from graphrag.support_field import support_fields
        self.assertEqual(support_fields("KSTARTUP", "행사ㆍ네트워크"), ["기타"])
        self.assertEqual(support_fields("KSTARTUP", "사업화"), ["창업"])
        self.assertEqual(support_fields("KSTARTUP", "판로·해외진출", "호주 현지 팝업스토어 참가"), ["수출"])
        self.assertEqual(support_fields("KSTARTUP", "판로ㆍ해외진출", "조선몰 입점 지원"), ["내수"])
        self.assertEqual(support_fields("KSTARTUP", "판로ㆍ해외진출", "참여기업 모집"), ["내수", "수출"])
        self.assertEqual(support_fields("KSTARTUP", "기술개발(R&amp;D)"), ["기술"])
        self.assertEqual(support_fields("BIZINFO", "금융"), ["금융"])


class ChunkTests(unittest.TestCase):
    def test_short_and_redaction_only_chunks_are_dropped(self):
        self.assertEqual(_chunk("N", "S", "x", "API", "창업교육"), [])
        self.assertEqual(_chunk("N", "S", "x", "API", "[REDACTED_CONTACT]" * 3), [])
        self.assertEqual(len(_chunk("N", "S", "x", "API", "창업 7년 이내 기업을 대상으로 사업화 자금을 지원합니다")), 1)


if __name__ == "__main__":
    unittest.main()
