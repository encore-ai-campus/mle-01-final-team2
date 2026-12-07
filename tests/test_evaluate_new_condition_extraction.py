import copy
import json
import tempfile
import unittest
from pathlib import Path
from tools.new_evalset_schema_adapter import adapt_atom
from tools import evaluate_new_condition_extraction as runner

class NewEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.d=Path(self.tmp.name)
        sid='TEST:1#s';text='SME ABC'
        a=dict(atomic_condition_id='A',source_condition_id='S',notice_id='TEST:1',condition_type='ELIGIBILITY',attribute='BUSINESS_TYPE',field='BUSINESS_TYPE',operator='EQ',value='SME',applicability_scope=None,reference_date=None,reference_date_text=None,fulfillment_phase='APPLICATION',requirement_kind='CURRENT_STATE',source_quote='SME',evidence=[dict(chunk_id=sid,start_char=0,end_char=3)])
        result=adapt_atom(a,{sid:text});g=result['gold'];g['review_status']='VERIFIED';c=result['condition'];c['source']['source_field']=sid+':text';g['source_field']=sid+':text'
        n=dict(notice_id='TEST:1',review_status='VERIFIED',adjudication_status='REVIEWED_COMPLETE',provided_scope_complete=True,whole_notice_complete=False,independent_human_review=True,source_condition_coverage_reviewed=True,semantic_overlap_status='CLEARED',hold=False)
        self.rows=dict(sections=[{'청크 ID':sid,'수집된 원문 그대로':text}],chunks=[dict(chunk_id=sid,notice_id='TEST:1',text=text)],atoms=[a],mapping=[dict(atomic_condition_id='A',source_condition_id='S',notice_id='TEST:1',gold_condition_id=g['gold_condition_id'])],gold=[g],predictions=[dict(notice_id='TEST:1',conditions=[c])],notices=[n],prior_ids=[])
        self.manifest=self.d/'manifest.json';self.save()

    def save(self):
        files={}
        for k,rows in self.rows.items():
            p=self.d/(k+'.jsonl');p.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8');files[k]=dict(path=p.name,sha256=runner.sha(p),records=len(rows))
        m=dict(files=files,runner_version=runner.VERSION,matching_policy=runner.POLICY,matcher_sha256=runner.sha(Path(runner.legacy.__file__)),evaluation_scope='PROVIDED_MATERIALS',kind='SYNTHETIC_TEST')
        self.manifest.write_text(json.dumps(m),encoding='utf-8')

    def score(self):
        self.save();r=runner.execute(self.manifest);self.assertEqual(r['status'],'EVALUATED',r);return r['metrics']['micro']

    def test_exact_and_reproducible(self):
        self.assertEqual(self.score()['tp'],1);self.assertEqual(runner.execute(self.manifest),runner.execute(self.manifest))

    def test_missing(self):
        self.rows['predictions'][0]['conditions']=[];r=self.score();self.assertEqual((r['tp'],r['fp'],r['fn']),(0,0,1))

    def test_spurious_duplicate(self):
        c=copy.deepcopy(self.rows['predictions'][0]['conditions'][0]);c['condition_id']='B';self.rows['predictions'][0]['conditions'].append(c)
        r=self.score();self.assertEqual((r['tp'],r['fp'],r['fn']),(1,1,0))

    def test_attribute_and_operator_mismatch(self):
        c=self.rows['predictions'][0]['conditions'][0];c['operator']='NEQ';r=self.score();self.assertEqual((r['tp'],r['fp'],r['fn']),(0,1,1))
        c['field']='INDUSTRY';r=self.score();self.assertEqual((r['tp'],r['fp'],r['fn']),(0,1,1))

    def test_partial_evidence(self):
        c=self.rows['predictions'][0]['conditions'][0];c['source']['location']['end_char']=7;c['source']['evidence_text']='SME ABC';c['raw_text']='SME ABC'
        r=self.score();self.assertEqual((r['tp'],r['fp'],r['fn']),(0,1,1));self.assertEqual(runner.execute(self.manifest)['metrics']['partial_match_diagnostics']['count'],1)

    def test_invalid_evidence_blocks(self):
        self.rows['gold'][0]['raw_text']='invented';self.save();self.assertEqual(runner.execute(self.manifest)['status'],'BLOCKED')

    def test_unreviewed_blocks(self):
        self.rows['gold'][0]['review_status']='UNREVIEWED';self.save();r=runner.execute(self.manifest);self.assertFalse(r['scores_computed']);self.assertIn('UNREVIEWED_GOLD',{e['code'] for e in r['errors']})

    def test_hash_blocks(self):
        (self.d/'gold.jsonl').write_text('{}\n');self.assertEqual(runner.execute(self.manifest)['status'],'BLOCKED')

    def test_incomplete_hold_and_overlap(self):
        n=self.rows['notices'][0];n['provided_scope_complete']=False;n['hold']=True;self.rows['prior_ids']=[dict(notice_id='TEST:1')];self.save()
        codes={e['code'] for e in runner.preflight(self.manifest)['errors']};self.assertTrue({'PROVIDED_SCOPE_INCOMPLETE','NOTICE_HOLD','PRIOR_DATA_OVERLAP'}<=codes)

    def test_no_silent_drop(self):
        self.rows['gold']=[];self.save();self.assertIn('GOLD_MAPPING_COVERAGE',{e['code'] for e in runner.preflight(self.manifest)['errors']})

    def test_policy_and_document_scope_block(self):
        self.rows['gold'][0]['source_field']='text';self.save()
        self.assertIn('UNSCOPED_GOLD_SOURCE_FIELD',{e['code'] for e in runner.preflight(self.manifest)['errors']})
        m=json.loads(self.manifest.read_text());m['matching_policy']='relaxed';self.manifest.write_text(json.dumps(m))
        self.assertIn('POLICY_VERSION_MISMATCH',{e['code'] for e in runner.preflight(self.manifest)['errors']})

if __name__=='__main__':unittest.main()
