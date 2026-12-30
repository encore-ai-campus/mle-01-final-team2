from datetime import date
import json
from pathlib import Path
import pytest
from tools.graphrag.evaluator import Profile, SAT, UNSAT, UNK
from tools.graphrag.object_fact_evaluator import evaluate_object_group, compare_fact
from tools.graphrag.v4_track_runner import index_atoms, load_evidence_index

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 8)
from tests.local_data import V4_ATOMS, V4_EVIDENCE, skip_module_unless

skip_module_unless(V4_ATOMS, V4_EVIDENCE)
ATOMS = index_atoms(map(json.loads, (ROOT/'outputs/v4_condition_integration_20261208/v4_atomic_conditions.jsonl').read_text(encoding='utf8').splitlines()))
EVIDENCE = load_evidence_index(ROOT/'outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl')


def fact(fid, value, obj='A', typ='FACTORY', **kw):
    return dict(fact_id=fid, value=value, object_id=obj, object_type=typ, state='PROVIDED',
                as_of=TODAY.isoformat(), source_kind='APPLICANT_DECLARATION', **kw)


def site(area=499):
    return [fact('business_site.enterprise_id', 'E'), fact('enterprise.manufacturing', True, 'E', 'ENTERPRISE'),
            fact('business_site.factory_registration', False),
            fact('business_site.manufacturing_area', area, unit='M2'),
            fact('business_site.building_use', 'FACTORY')]


def run_site(facts):
    return evaluate_object_group('FACTORY', ATOMS, EVIDENCE, Profile(fact_contract={'facts':facts}),
                                 object_id='A', enterprise_id='E', today=TODAY)


@pytest.mark.parametrize('area,expected', [(499,SAT),(500,UNSAT),(501,UNSAT)])
def test_real_n02_boundary(area, expected):
    assert run_site(site(area))['status'] == expected


def test_cross_site_cannot_supply_area_or_use():
    facts=site(); facts[-1]['object_id']='B'
    assert run_site(facts)['status'] == UNK


@pytest.mark.parametrize('state', ['MISSING','CONFLICT'])
def test_site_unresolved(state):
    facts=site(); facts[-1].update(state=state,value=None)
    assert run_site(facts)['status']==UNK


@pytest.mark.parametrize('end,expected', [('2026-12-08',SAT),('2026-12-07',UNK),(None,UNK)])
def test_real_n11_certification(end,expected):
    org=ATOMS['V4A:AB1558F3ABC69E1977172D04']
    facts=[fact('research_org.enterprise_id','E',typ='RESEARCH_ORG'),fact('research_org.kind','RESEARCH_INSTITUTE',typ='RESEARCH_ORG'),
           fact('certification.koita',True,typ='RESEARCH_ORG',issuer='KOITA',valid_from='2026-01-01',valid_until=end)]
    p=Profile(fact_contract={'facts':facts,'track_selections':[dict(notice_id=org['notice_id'],track_id=org['track'],state='PROVIDED')]})
    assert evaluate_object_group('RESEARCH_ORG',ATOMS,EVIDENCE,p,object_id='A',enterprise_id='E',today=TODAY)['status']==expected
    facts[-1]['object_id']='B'
    assert evaluate_object_group('RESEARCH_ORG',ATOMS,EVIDENCE,p,object_id='A',enterprise_id='E',today=TODAY)['status']==UNK


def test_date_and_user_trust_are_not_inferred():
    f=fact('business_site.factory_registration', True, source='test')
    f['source_kind']='GOVERNMENT_VERIFICATION';f['server_verified']=True
    p=Profile(fact_contract={'facts':[f]})
    args=dict(notice_id='N',track_id=None,object_type='FACTORY',object_id='A')
    assert compare_fact(p,f['fact_id'],True,**args,today=TODAY)[0]==UNK
    assert compare_fact(p,f['fact_id'],True,**args,today=None)[0]==UNK


@pytest.mark.parametrize('state', ['MISSING', 'CONFLICT'])
def test_certificate_unresolved_and_typed_contract(state):
    from api.schemas.eligibility import ProfileFactContract
    f=fact('certification.koita',None,typ='RESEARCH_ORG',issuer='KOITA')
    f['state']=state
    contract=ProfileFactContract(facts=[f])
    p=Profile(fact_contract=contract.model_dump(mode='json'))
    assert compare_fact(p,'certification.koita',True,notice_id='N',track_id=None,
        object_type='RESEARCH_ORG',object_id='A',today=TODAY,certificate=True,issuer='KOITA')[0]==UNK


def test_explicit_certificate_absence():
    f=fact('certification.koita',False,typ='RESEARCH_ORG',issuer='KOITA')
    p=Profile(fact_contract={'facts':[f]})
    assert compare_fact(p,'certification.koita',True,notice_id='N',track_id=None,
        object_type='RESEARCH_ORG',object_id='A',today=TODAY,certificate=True,issuer='KOITA')[0]==UNSAT


def test_mixed_strength_group_never_promotes_soft_failure(v4_data=None):
    from tools.graphrag.v4_track_runner import _evaluate_section_root
    from tools.graphrag.regions import RegionGraph
    original = ATOMS['V4A:D973FA531F0DA64E8DCA42BD']
    hard = dict(original, condition_id='SYN:H', track=None, strength='hard', strength_basis='REVIEWED_EXPLICIT')
    # ADR-0012 / user decision X-2: a reviewed, known soft mismatch may make
    # the raw tree UNSAT, but it must not become a hard failure.
    soft = dict(original, condition_id='SYN:S', track=None, strength='soft', strength_basis='REVIEWED_EXPLICIT',value='협동조합')
    entry=dict(semantic_relation_status='REVIEW_SPECIFIED', notice_id=original['notice_id'],root=dict(
        node_type='LOGICAL_GROUP',operator='AND',children=[dict(node_type='CONDITION_REF',condition_id='SYN:H'),
                                                        dict(node_type='CONDITION_REF',condition_id='SYN:S')]))
    p=Profile(business_types=[original['value']])
    result=_evaluate_section_root(entry,{'SYN:H':hard,'SYN:S':soft},p,RegionGraph(),'selected',TODAY,EVIDENCE)
    assert result['status']==UNSAT
    assert result['hard_status']==UNK


def test_unsupported_other_condition_remains_unknown_in_mixed_group():
    from tools.graphrag.v4_track_runner import _evaluate_section_root
    from tools.graphrag.regions import RegionGraph
    original = ATOMS['V4A:D973FA531F0DA64E8DCA42BD']
    hard = dict(original, condition_id='SYN:H', track=None, strength='hard', strength_basis='REVIEWED_EXPLICIT')
    soft = dict(original, condition_id='SYN:S', track=None, strength='soft', strength_basis='REVIEWED_EXPLICIT', value='OTHER')
    entry = dict(semantic_relation_status='REVIEW_SPECIFIED', notice_id=original['notice_id'], root={
        'node_type':'LOGICAL_GROUP','operator':'AND','children':[
            {'node_type':'CONDITION_REF','condition_id':'SYN:H'},
            {'node_type':'CONDITION_REF','condition_id':'SYN:S'}]})
    result = _evaluate_section_root(entry, {'SYN:H':hard,'SYN:S':soft},
                                    Profile(business_types=[original['value']]), RegionGraph(),
                                    'selected', TODAY, EVIDENCE)
    assert result['condition_results'][0]['status'] == SAT
    assert result['condition_results'][1]['status'] == UNK
    assert result['status'] == UNK
    assert result['hard_status'] == UNK
