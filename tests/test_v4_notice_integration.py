from datetime import date
import json
from pathlib import Path
import pytest
from tools.graphrag.evaluator import Profile, SAT, UNSAT, UNK
from tools.graphrag.v4_notice_runner import evaluate_v4_notice, binding_inventory
from tools.graphrag.v4_track_runner import index_atoms, load_evidence_index
from tools.graphrag.remaining_attribute_evaluator import evaluate_candidate, BINDINGS
from tools.graphrag.object_fact_evaluator import compare_fact
from api.schemas.eligibility import resolve_profile_fact_record, ProfileFact

ROOT=Path(__file__).resolve().parents[1]
TODAY=date(2026,12,8)
ATOMS=index_atoms(map(json.loads,(ROOT/'outputs/v4_condition_integration_20261208/v4_atomic_conditions.jsonl').read_text(encoding='utf8').splitlines()))
NOTICES=list(map(json.loads,(ROOT/'outputs/v4_condition_integration_20261208/v4_notice_logic.jsonl').read_text(encoding='utf8').splitlines()))
EVIDENCE=load_evidence_index(ROOT/'outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl')


@pytest.mark.parametrize('notice',NOTICES,ids=[n['notice_label'] for n in NOTICES])
def test_real_notices_incomplete_never_eligible(notice):
    r=evaluate_v4_notice(notice,ATOMS,EVIDENCE,Profile(),today=TODAY)
    assert r['verdict']=='NEEDS_CHECK'
    assert not r['gates']['whole_notice_complete']
    assert len({c['condition_id'] for c in r['conditions']})==len(r['conditions'])


def fact(value='CORPORATION',**kw):
    return dict(fact_id='enterprise.legal_form',value=value,state='PROVIDED',object_id='E',object_type='ENTERPRISE',
                as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION',code_system='KR_LEGAL_FORM_V1',**kw)


@pytest.mark.parametrize('value',[[],{},False,'UNDEFINED',1])
def test_enum_invalid_is_unknown_not_unsat(value):
    atom=ATOMS['V4A:37C8472958750FA5EE8450C6']
    r=evaluate_candidate(atom,EVIDENCE,Profile(fact_contract={'facts':[fact(value)]}),enterprise_id='E',today=TODAY)
    assert r['status']==UNK
    with pytest.raises(ValueError): ProfileFact.model_validate(fact(value))


@pytest.mark.parametrize('extra',[{'as_of':None,'state':'AS_OF_UNKNOWN'}, {'as_of':None,'state':'CONFLICT'},
                                 {'as_of':'2026-12-08','state':'CONFLICT'}])
def test_specific_unresolved_shadows_general(extra):
    common=fact()
    scoped={**common,'notice_id':'N','value':None,**extra}
    assert resolve_profile_fact_record([common,scoped],fact_id=common['fact_id'],notice_id='N',track_id=None,
                                       object_type='ENTERPRISE',object_id='E',as_of=TODAY) is None


@pytest.mark.parametrize('validity',[{'valid_until':'2026-12-07'},{'valid_from':'2026-12-09'},
                                  {'valid_until':'invalid'},{'valid_from':'2026-12-09','valid_until':'2026-12-08'}])
def test_general_fact_validity_fails_unknown(validity):
    f=fact(**validity)
    atom=ATOMS['V4A:37C8472958750FA5EE8450C6']
    r=evaluate_candidate(atom,EVIDENCE,Profile(fact_contract={'facts':[f]}),enterprise_id='E',today=TODAY)
    assert r['status']==UNK


def test_binding_registry_is_disjoint():
    assert len(binding_inventory())==19


def test_cross_notice_context_conflict_blocks_before_evaluation():
    n=dict(NOTICES[0]);cid=n['application_root']['children'][0]['children'][0]['condition_id']
    n['sections']={'COMMON_REQUIRED':[dict(section_id='bad',semantic_relation_status='REVIEW_SPECIFIED',root={
        'node_type':'CONDITION_REF','condition_id':cid,'object_id':'other'})]}
    r=evaluate_v4_notice(n,ATOMS,EVIDENCE,Profile(),today=TODAY)
    assert cid in r['preflight']['conflicting_ids']
    assert next(c for c in r['conditions'] if c['condition_id']==cid)['raw_predicate_status']==UNK


def test_n02_group_and_leaf_link_without_double_counting():
    from test_object_fact_evaluator import site
    n=next(n for n in NOTICES if n['notice_label']=='N02')
    r=evaluate_v4_notice(n,ATOMS,EVIDENCE,Profile(fact_contract={'facts':site()}),today=TODAY,enterprise_id='E',factory_id='A')
    assert r['groups'][0]['status']==SAT
    section=next(s for s in r['sections'] if s['section_id']=='N02-SRC-005:1')
    assert section['status']==SAT
    assert r['verdict']=='NEEDS_CHECK' and not r['gates']['hold_clear']
    assert len(r['groups'][0]['conditions'])==4


def test_research_org_requires_enterprise_affiliation():
    from test_object_fact_evaluator import fact as ofact
    n=next(n for n in NOTICES if n['notice_label']=='N11')
    track=ATOMS['V4A:AB1558F3ABC69E1977172D04']['track']
    facts=[ofact('research_org.kind','RESEARCH_INSTITUTE',typ='RESEARCH_ORG'),
           ofact('certification.koita',True,typ='RESEARCH_ORG',issuer='KOITA',valid_from='2026-01-01',valid_until='2026-12-31')]
    p=Profile(fact_contract={'facts':facts,'track_selections':[dict(notice_id=n['notice_id'],track_id=track,state='PROVIDED')]})
    a=evaluate_v4_notice(n,ATOMS,EVIDENCE,p,today=TODAY,enterprise_id='E',research_org_id='A')
    assert a['groups'][0]['status']==UNK
    facts.append(ofact('research_org.enterprise_id','E',typ='RESEARCH_ORG'))
    b=evaluate_v4_notice(n,ATOMS,EVIDENCE,p,today=TODAY,enterprise_id='E',research_org_id='A')
    assert b['groups'][0]['status']==SAT
    assert next(s for s in b['sections'] if s['section_id']=='N11-SRC-002:1')['status']==SAT


@pytest.mark.parametrize('national,local',[(False,False),(True,False),(False,True),(True,True),(None,False)])
def test_tax_raw_or_then_composite_exclusion(national,local):
    n=next(n for n in NOTICES if n['notice_label']=='N01')
    facts=[dict(fact_id='enterprise.tax_arrears.'+suffix,value=value,state='PROVIDED',object_type='ENTERPRISE',
                object_id='E',as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION')
           for suffix,value in [('national',national),('local',local)] if value is not None]
    r=evaluate_v4_notice(n,ATOMS,EVIDENCE,Profile(fact_contract={'facts':facts}),enterprise_id='E',today=TODAY)
    tax={c['condition_id']:c for c in r['conditions'] if c['condition_id'] in BINDINGS and 'tax_arrears' in BINDINGS[c['condition_id']]['fact_id']}
    assert len(tax)==2
    for c in tax.values():
        value=national if BINDINGS[c['condition_id']]['fact_id'].endswith('national') else local
        assert c['raw_predicate_status']==(UNK if value is None else SAT if value else UNSAT)
    assert r['verdict']=='NEEDS_CHECK'


@pytest.mark.parametrize('progress,intent', [('IN_PROGRESS','NOT_INTENDED'),('NOT_STARTED','INTENDED'),('NOT_STARTED','NOT_INTENDED')])
def test_n04_reviewed_succession_or(progress,intent):
    n=next(n for n in NOTICES if n['notice_label']=='N04')
    facts=[dict(fact_id=fid,value=value,state='PROVIDED',object_id='E',object_type='ENTERPRISE',
                as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION') for fid,value in
           [('enterprise.succession_status',progress),('enterprise.succession_intent',intent)]]
    p=Profile(business_types=['\uc911\uc18c\uae30\uc5c5'],sme_status='certified',fact_contract={'facts':facts})
    r=evaluate_v4_notice(n,ATOMS,EVIDENCE,p,enterprise_id='E',today=TODAY)
    s=next(s for s in r['sections'] if s['section_id']=='N04-SRC-001:1')
    assert s['status']==(UNSAT if progress=='NOT_STARTED' and intent=='NOT_INTENDED' else SAT)
    assert r['verdict']=='NEEDS_CHECK'


def test_completeness_flag_alone_does_not_bypass_gate():
    n=dict(NOTICES[0],whole_notice_completeness_confirmed=True)
    assert evaluate_v4_notice(n,ATOMS,EVIDENCE,Profile(),today=TODAY)['verdict']=='NEEDS_CHECK'


def test_explicit_hard_and_failure_is_allowed_but_soft_failure_is_not():
    import copy
    original=ATOMS['V4A:D973FA531F0DA64E8DCA42BD']
    for strength,expected in [('hard','NOT_ELIGIBLE'),('soft','NEEDS_CHECK')]:
        atom=dict(original,track=None,strength=strength,strength_basis='REVIEWED_EXPLICIT')
        leaf=dict(node_type='CONDITION_REF',condition_id=atom['condition_id'])
        n=dict(notice_id=atom['notice_id'],notice_label='SYN',application_root=leaf,track_roots={},
               root_relation_status='REVIEW_SPECIFIED_AND',sections={'COMMON_REQUIRED':[dict(section_id='s',root=leaf,
               semantic_relation_status='REVIEW_SPECIFIED',independently_required=True)]})
        r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(business_types=['OTHER']),today=TODAY)
        assert r['verdict']==expected


@pytest.mark.parametrize('label',['N06','N14'])
def test_integrated_selected_track_never_evaluates_other_track(label):
    n=next(n for n in NOTICES if n['notice_label']==label)
    for track in n['track_roots']:
        p=Profile(fact_contract={'track_selections':[dict(notice_id=n['notice_id'],track_id=track,state='PROVIDED')]})
        r=evaluate_v4_notice(n,ATOMS,EVIDENCE,p,today=TODAY)
        assert all(ATOMS[c['condition_id']].get('track') in (None,track) for c in r['conditions'])
        assert all(s['track'] in (None,track) for s in r['sections'])


@pytest.mark.parametrize('bad_date',[None,'2026-12-08',123,[],{}])
def test_invalid_entry_date_is_unknown(bad_date):
    cid='V4A:37C8472958750FA5EE8450C6'
    assert evaluate_candidate(ATOMS[cid],EVIDENCE,Profile(),enterprise_id='E',today=bad_date)['status']==UNK


def test_complete_synthetic_gate_requires_all_checks():
    atom=dict(ATOMS['V4A:D973FA531F0DA64E8DCA42BD'],track=None)
    leaf=dict(node_type='CONDITION_REF',condition_id=atom['condition_id'])
    n=dict(notice_id=atom['notice_id'],notice_label='SYN',application_root=leaf,root_relation_status='REVIEW_SPECIFIED_AND',
           whole_notice_completeness_confirmed=True,sections={'COMMON_REQUIRED':[dict(root=leaf,semantic_relation_status='REVIEW_SPECIFIED')]})
    r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(business_types=[atom['value']]),today=TODAY)
    assert r['verdict']=='ELIGIBLE'
    r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(),today=TODAY)
    assert r['verdict']=='NEEDS_CHECK'
