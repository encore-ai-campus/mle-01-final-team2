import json
from datetime import date
from pathlib import Path
import pytest
from tools.graphrag.evaluator import Profile, SAT, UNSAT, UNK
from tools.graphrag.remaining_attribute_evaluator import BINDINGS, evaluate_candidate
from tools.graphrag.v4_track_runner import index_atoms, load_evidence_index

ROOT=Path(__file__).resolve().parents[1]
from tests.local_data import V4_ATOMS, V4_EVIDENCE, skip_module_unless

skip_module_unless(V4_ATOMS, V4_EVIDENCE)
ATOMS=index_atoms(map(json.loads,(ROOT/'outputs/v4_condition_integration_20261208/v4_atomic_conditions.jsonl').read_text(encoding='utf8').splitlines()))
EVIDENCE=load_evidence_index(ROOT/'outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl')
TODAY=date(2026,12,8)


@pytest.mark.parametrize('cid',list(BINDINGS))
@pytest.mark.parametrize('scenario',['match','mismatch','missing','conflict','wrong_date','wrong_object'])
def test_actual_candidate(cid,scenario):
    atom=ATOMS[cid];b=BINDINGS[cid];v=b['expected']
    if scenario=='mismatch':
        v=not v if type(v) is bool else {'CORPORATION':'INDIVIDUAL_BUSINESS','INDIVIDUAL_BUSINESS':'CORPORATION','IN_PROGRESS':'NOT_STARTED','INTENDED':'NOT_INTENDED'}[v]
    f=dict(fact_id=b['fact_id'],state='PROVIDED',value=v,object_type='ENTERPRISE',object_id='E',
           as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION',code_system='KR_LEGAL_FORM_V1')
    if scenario=='conflict':f.update(state='CONFLICT',value=None)
    if scenario=='wrong_date':f['as_of']='2026-12-07'
    if scenario=='wrong_object':f['object_id']='OTHER'
    facts=[] if scenario=='missing' else [f]
    selections=[dict(notice_id=atom['notice_id'],track_id=atom['track'],state='PROVIDED')] if atom.get('track') else []
    p=Profile(fact_contract=dict(facts=facts,track_selections=selections))
    r=evaluate_candidate(atom,EVIDENCE,p,enterprise_id='E',today=TODAY)
    raw=SAT if scenario=='match' else UNSAT if scenario=='mismatch' else UNK
    assert r.get('raw_predicate_status')==raw, r
    assert evaluate_candidate(atom,EVIDENCE,p,enterprise_id='E',today=None)['status']==UNK


def test_site_registration_or_and_negative_area():
    from test_object_fact_evaluator import site,run_site
    facts=site(-1)
    assert run_site(facts)['status']==UNK

    next(f for f in facts if f['fact_id']=='business_site.factory_registration')['value']=True
    assert run_site(facts)['status']==SAT
    next(f for f in facts if f['fact_id']=='business_site.enterprise_id')['value']='OTHER'
    assert run_site(facts)['status']==UNK


def test_synthetic_exact_numeric_and_date_boundaries():
    from tools.graphrag.object_fact_evaluator import compare_fact
    args=dict(notice_id='N',track_id=None,object_type='ENTERPRISE',object_id='E',today=TODAY)
    f=dict(fact_id='enterprise.synthetic',state='PROVIDED',value=500,object_type='ENTERPRISE',object_id='E',as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION',unit='PERSON')
    p=Profile(fact_contract={'facts':[f]})
    assert compare_fact(p,f['fact_id'],500,**args,operator='LTE',unit='PERSON')[0]==SAT
    assert compare_fact(p,f['fact_id'],500,**args,operator='LT',unit='PERSON')[0]==UNSAT
    assert compare_fact(p,f['fact_id'],500,**args,operator='LTE',unit='M2')[0]==UNK
    f['value']='2026-12-08'
    assert compare_fact(p,f['fact_id'],'2026-12-08',**args,operator='DATE_LTE')[0]==SAT
    assert compare_fact(p,f['fact_id'],'2026-12-08',**args,operator='DATE_LT')[0]==UNSAT
