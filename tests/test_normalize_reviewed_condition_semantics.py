import copy
import csv
import json
import tempfile
import unittest
from pathlib import Path
from tools.normalize_reviewed_condition_semantics import (
    ROOT,SOURCE,normalize_record,parse_formula,review_formula,bind,truth,
    equivalent_local,scoped_duration,read,validators,run,
)
from tools.new_evalset_schema_adapter import adapt_atom
from tests.local_data import NORM_FOLLOWUP, NORM_REVIEW, needs

def record(reason,cid='SYNTHETIC-PARENT',decision='수정'):
    a=dict(atomic_condition_id=cid,source_condition_id='SRC',notice_id='TEST:1',condition_type='ELIGIBILITY',attribute='QUALITATIVE_QUALIFICATION',field='QUALITATIVE_QUALIFICATION',operator=None,value=None,applicability_scope=None,reference_date=None,reference_date_text=None,fulfillment_phase='APPLICATION',requirement_kind='CURRENT_STATE',source_quote='공고 원문',evidence=[dict(chunk_id='TEST:1#S',start_char=0,end_char=5)])
    g=adapt_atom(a,{'TEST:1#S':'공고 원문'})['gold']
    return dict(original_atomic_condition_id=cid,source_condition_id='SRC',notice_id='TEST:1',human_decision=decision,human_reason=reason,notice_hold=False,candidates=[dict(candidate_atomic_condition_id=cid,structured_candidate=a,gold_candidate=g,unresolved=['NO_UNAMBIGUOUS_FIELD_PATCH'],review_status='UNREVIEWED')],review_status='UNREVIEWED')

class ReviewedNormalizationTests(unittest.TestCase):
    def test_explicit_and_or_not_three_values(self):
        t=parse_formula('(A OR B) AND NOT C');ids={'A':'I1','B':'I2','C':'I3'};compiled=bind(t,ids)
        self.assertEqual(equivalent_local(t,compiled,ids),'PASS_LOCAL_TRUTH_TABLE_ONLY')
        self.assertEqual(truth(t,{'A':'UNSAT','B':'UNKNOWN','C':'UNSAT'}),'UNKNOWN')
        self.assertEqual(truth(t,{'A':'SAT','B':'UNSAT','C':'SAT'}),'UNSAT')

    def test_natural_exclusion_not(self):
        t,mode=review_formula('신규·갱신·변경과 무관한 사후관리 검사를 제외 대상으로 명시.')
        self.assertEqual(t['operator'],'AND');self.assertEqual(t['children'][0]['operator'],'NOT')
        self.assertEqual(t['children'][0]['children'][0]['operator'],'OR')

    def test_scope_not_boolean_operand(self):
        t,mode=review_formula('지원기관 트랙에 한정하여 (공기업 OR 준정부기관) AND 관계 법령에 따른 설립 요건 AND 관리기본계획상 입주자격으로 구조화하고 외부 기준은 미확정.')
        self.assertEqual(t['operator'],'AND');self.assertEqual(t['children'][0]['children'][0]['operator'],'OR')

    def test_scoped_duration_not_business_age(self):
        r=record('일반 업력이 아닌 대구광역시 동구 내 영업 기간 3개월 이상으로 명시.')
        c=normalize_record(r)['candidates'][0];g=c['gold_candidate']
        self.assertNotEqual(g['field'],'BUSINESS_AGE');self.assertIsNone(g['operator'])
        self.assertEqual(g['value']['comparison'],'GTE');self.assertEqual(g['value']['threshold'],3)
        self.assertEqual(g['value']['location_text'],'대구광역시 동구');self.assertEqual(g['unit'],'MONTH')
        self.assertIsNone(g['value']['reference_date']);self.assertIsNone(g['value']['start_event'])
        self.assertFalse(g['decision_possible']);self.assertIsNone(g['value']['truth_value'])
        self.assertEqual(list(validators()['gold'].iter_errors(g)),[])

    def test_generic_different_locality_and_id(self):
        a=normalize_record(record('서울특별시 마포구 내 영업 기간 6개월 이상으로 명시.','X'))
        b=normalize_record(record('서울특별시 마포구 내 영업 기간 6개월 이상으로 명시.','UNRELATED-ID'))
        self.assertEqual(a['candidates'][0]['gold_candidate']['value'],b['candidates'][0]['gold_candidate']['value'])
        self.assertEqual(a['candidates'][0]['gold_candidate']['value']['threshold'],6)

    def test_approval_and_hold_exactly_preserved(self):
        for decision in ['승인','보류']:
            r=record('기존 의미 유지',decision=decision);self.assertEqual(normalize_record(r),r)

    def test_missing_evidence_stays_held(self):
        r=record('원문 부족',decision='보류');r['candidates'][0]['gold_candidate']=None
        self.assertIsNone(normalize_record(r)['candidates'][0]['gold_candidate'])

    def test_unknown_qualitative_never_true(self):
        c=normalize_record(record('혁신성의 세부 기준 미확정.'))['candidates'][0]
        self.assertIsNone(c['gold_candidate']['operator']);self.assertIsNone(c['gold_candidate']['value']['truth_value'])
        self.assertFalse(c['gold_candidate']['structure_capable'])
        self.assertTrue(any('OPEN_OR_EXTERNAL' in u for u in c['unresolved']))

    def test_input_not_mutated(self):
        r=record('(A OR B) AND C로 구조화하고 트랙 예외는 미확정.');before=copy.deepcopy(r)
        normalize_record(r);self.assertEqual(r,before)

    @needs(*NORM_REVIEW, *NORM_FOLLOWUP)
    def test_all_thirteen_and_eight_regressions(self):
        old=read(SOURCE/'normalization_review_candidates.jsonl');byid={r['original_atomic_condition_id']:r for r in old}
        with (SOURCE/'followup_diagnosis/normalization_blocker_analysis.csv').open(encoding='utf-8-sig') as f:ids13={r['original_atomic_condition_id'] for r in csv.DictReader(f)}
        with (SOURCE/'followup_diagnosis/human_review_alignment_report.csv').open(encoding='utf-8-sig') as f:ids8={r['original_atomic_condition_id'] for r in csv.DictReader(f) if r['split_predicates_distinguishable_in_gold']=='False'}
        self.assertEqual((len(ids13),len(ids8)),(13,8))
        for cid in ids13|ids8:
            with self.subTest(cid=cid):
                out=normalize_record(byid[cid]);self.assertEqual(out['human_reason'],byid[cid]['human_reason'])
                self.assertEqual(out['notice_hold'],byid[cid]['notice_hold'])
                self.assertEqual(out['normalization_v2']['local_equivalence'],'PASS_LOCAL_TRUTH_TABLE_ONLY')
                gs=[c['gold_candidate'] for c in out['candidates']]
                self.assertTrue(all(not list(validators()['gold'].iter_errors(g)) for g in gs))
                sigs=[json.dumps(g['value'],sort_keys=True,ensure_ascii=False) for g in gs]
                self.assertEqual(len(set(sigs)),len(sigs))
                self.assertTrue(all('review_instruction' not in g['value'] for g in gs))
                self.assertTrue(all(not g['decision_possible'] for g in gs))

    @needs(*NORM_REVIEW)
    def test_future_obligation_not_current_completion(self):
        for r in read(SOURCE/'normalization_review_candidates.jsonl'):
            if any(c['gold_candidate'] and c['gold_candidate']['requirement_kind']=='FULFILLMENT_OBLIGATION' for c in r['candidates']):
                out=normalize_record(r)
                self.assertEqual(out['candidates'],r['candidates'])
                self.assertEqual(out['human_reason'],r['human_reason'])

    def test_track_exception_formula(self):
        r=normalize_record(record('登録 OR (面積 AND 用途)로 구조화하고 제조업은 별도 AND.'))
        self.assertEqual(r['normalization_v2']['logic_candidate']['operator'],'OR')
        self.assertEqual(r['normalization_v2']['logic_candidate']['children'][1]['operator'],'AND')
        self.assertIn('제조업',r['normalization_v2']['human_instruction'])
        self.assertFalse(r['normalization_v2']['global_logic_confirmed'])

if __name__=='__main__':unittest.main()
