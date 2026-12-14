import json
import unittest
from pathlib import Path

from tests.test_condition_schema import make_validator
from tools.build_condition_logic import build_collection
from tools.condition_extractor_context_v1 import extract_context_candidates
from tools.extract_condition_candidates import LLMProvider, extract_one


def row(text):
    return {'notice_id':'TEST:1','source_system':'BIZINFO','raw_text':text,'evidence':[{'chunk_ids':[]}]}

class ExtractorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator=make_validator()
        cls.schemas=Path('schemas/conditions')
        from jsonschema import Draft202012Validator, FormatChecker
        from referencing import Registry, Resource
        resources=[]; root=None
        for p in cls.schemas.glob('*.schema.json'):
            s=json.loads(p.read_text(encoding='utf-8')); resources.append((s['$id'],Resource.from_contents(s)))
            if p.name=='condition-v1.schema.json': root=s
        cls.condition_validator=Draft202012Validator(root,registry=Registry().with_resources(resources),format_checker=FormatChecker())
    def test_numeric_boundaries_age_business_and_region(self):
        cs=extract_one(row('창업 후 7년 이하이며, 중소기업이고 서울특별시에 소재'))
        self.assertTrue(any(c['field']=='BUSINESS_AGE' and c['operator']=='LTE' and c['value']==7 for c in cs))
        self.assertTrue(any(c['field']=='BUSINESS_TYPE' for c in cs)); self.assertTrue(any(c['field']=='BUSINESS_LOCATION' for c in cs))
    def test_exclusion_preference_and_unclassified_remain_unverified(self):
        cs=extract_one(row('다만 체납기업은 제외한다. 여성기업은 가점 대상.'))
        self.assertTrue(all(c['decision_eligible'] is False for c in cs))
        self.assertTrue(all(c['review_status']!='VERIFIED' for c in cs))
        self.assertIn('EXCLUSION',[c['condition_type'] for c in cs]); self.assertIn('PREFERENCE',[c['condition_type'] for c in cs])
    def test_attribute_in_exclusion_sentence_is_held_for_review(self):
        text='창업 후 3년 이하인 기업은 신청 제외'
        cs=extract_one(row(text))
        age=[c for c in cs if c['raw_text']==text]
        self.assertEqual(len(age),1)
        self.assertEqual(age[0]['condition_type'],'UNCLASSIFIED')
        self.assertIsNone(age[0]['field'])
        self.assertFalse(age[0]['decision_eligible'])
        self.assertEqual(age[0]['source']['evidence_text'],text)
    def test_business_age_operator_boundaries_are_preserved(self):
        expected={'미만':'LT','이하':'LTE','초과':'GT','이상':'GTE'}
        for phrase,operator in expected.items():
            with self.subTest(phrase=phrase):
                cs=extract_one(row(f'창업 후 3년 {phrase}'))
                age=next(c for c in cs if c['field']=='BUSINESS_AGE')
                self.assertEqual((age['operator'],age['value'],age['unit']),(operator,3.0,'YEAR'))
    def test_explicit_age_range_without_context_is_extracted(self):
        cs=extract_context_candidates(row('만 19세 이상 39세 이하'))
        age=next((c for c in cs if c['field']=='APPLICANT_AGE' and c['operator']=='BETWEEN'),None)
        self.assertIsNotNone(age)
        self.assertEqual(age['value'],{'lower':{'value':19,'inclusive':True},'upper':{'value':39,'inclusive':True}})
    def test_applicant_type_or_business_age_is_grouped_as_or(self):
        text='예비창업자 또는 창업 3년 미만 기업'
        source=row(text)
        cs=extract_context_candidates(source)
        applicant=next(c for c in cs if c['field']=='APPLICANT_TYPE')
        self.assertEqual(applicant['value'],'예비창업자')
        self.assertFalse(any(c['field']=='BUSINESS_TYPE' and c['value']=='예비창업자' for c in cs))
        collection,_=build_collection('ELIGIBILITY',cs,source)
        self.assertEqual(collection['logical_roots'][0]['operator'],'OR')
    def test_excluded_industry_is_not_emitted_as_positive_eligibility(self):
        cs=extract_context_candidates(row('인공지능 업종 제외'))
        self.assertFalse(any(c['field']=='INDUSTRY' and c['condition_type']=='ELIGIBILITY' for c in cs))
    def test_spaced_money_unit_and_and_relation_are_preserved(self):
        text='업력 3년 이상이면서 매출액 10억 원 이하'
        cs=extract_one(row(text))
        revenue=next((c for c in cs if c['field']=='REVENUE_FINANCIAL'),None)
        self.assertIsNotNone(revenue)
        self.assertEqual((revenue['value'],revenue['unit'],revenue['operator']),(10.0,'억원','LTE'))
        collection,_=build_collection('ELIGIBILITY',cs,row(text))
        self.assertEqual(collection['logical_roots'][0]['operator'],'AND')
    def test_track_specific_conditions_remain_unresolved_and_review_only(self):
        text='A 트랙은 업력 3년 미만, B 트랙은 매출액 10억원 이하'
        source=row(text)
        cs=extract_one(source)
        collection,_=build_collection('ELIGIBILITY',cs,source)
        self.assertEqual(collection['logical_roots'][0]['operator'],'UNRESOLVED')
        self.assertTrue(all(not c['decision_eligible'] for c in collection['conditions']))
    def test_missing_reference_date_stays_unknown(self):
        cs=extract_one(row('업력 3년 이내'))
        age=next(c for c in cs if c['field']=='BUSINESS_AGE')
        self.assertEqual(age['reference_date']['date_type'],'UNKNOWN')
        self.assertIsNone(age['reference_date']['value'])
    def test_evidence_offsets_match_raw_source_and_schema(self):
        text='대상 요건:\n중소기업이며 창업 후 3년 미만'
        for c in extract_one(row(text)):
            self.assertEqual(text[c['source']['location']['start_char']:c['source']['location']['end_char']],c['source']['evidence_text'])
            self.assertFalse(list(self.condition_validator.iter_errors(c)))
    def test_no_synthetic_values_and_llm_failure_closed(self):
        cs=extract_one(row('매출 실적이 일정 기준 이상이어야 함'))
        self.assertTrue(all(c['decision_eligible'] is False for c in cs))
        self.assertEqual(LLMProvider().extract('원문',model='none',prompt_version='v1')['status'],'NOT_CONFIGURED')
    def test_deterministic_ids(self):
        self.assertEqual([c['condition_id'] for c in extract_one(row('중소기업, 창업 후 3년 이내'))],[c['condition_id'] for c in extract_one(row('중소기업, 창업 후 3년 이내'))])
    def test_multiple_types_regions_and_explanatory_text(self):
        cs=extract_one(row('중소기업과 소상공인 대상, 서울과 경기 소재기업 신청 가능'))
        types=[c['raw_text'] for c in cs if c['field']=='BUSINESS_TYPE']
        regions=[c['raw_text'] for c in cs if c['field']=='BUSINESS_LOCATION']
        self.assertIn('중소기업',types); self.assertIn('소상공인',types)
        self.assertIn('서울',regions); self.assertIn('경기',regions)
        self.assertTrue(all(c['decision_eligible'] is False for c in cs))

if __name__=='__main__': unittest.main()
