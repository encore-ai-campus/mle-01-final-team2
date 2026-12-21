import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from api.schemas.eligibility import ProfileFact, resolve_profile_fact_record
from tools.graphrag.evaluator import INVERT, SAT, UNK, UNSAT, Profile
from tools.graphrag.object_fact_evaluator import compare_fact
from tools.graphrag.remaining_attribute_evaluator import BINDINGS, evaluate_candidate
from tools.graphrag.v4_notice_runner import (
    _logic_version,
    binding_inventory,
    evaluate_v4_notice,
    preflight,
)
from tools.graphrag.v4_track_runner import index_atoms, load_evidence_index

ROOT=Path(__file__).resolve().parents[1]
TODAY=date(2026,12,8)
from tests.local_data import V4_ATOMS, V4_NOTICE_LOGIC, V4_EVIDENCE, skip_module_unless

skip_module_unless(V4_ATOMS, V4_NOTICE_LOGIC, V4_EVIDENCE)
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


def test_specific_stale_fact_does_not_fall_back_to_general_fact():
    common=fact()
    scoped={**common,'notice_id':'N','value':'INDIVIDUAL_BUSINESS','as_of':'2026-12-07'}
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
    inventory = binding_inventory()
    assert len(inventory) == 26
    assert inventory["GOLD:O6U26VAK3ZOX77LV642OA2YK"] == "profile"
    assert inventory["GOLD:WGR3ADSM74UKPQUKFD4Y7P7M"] == "profile"
    assert inventory["GOLD:KBIDA2HHOYVOUOMGQCXGEEVO"] == "profile"
    assert inventory["GOLD:IHZZPRRTR6FDUBPVSBXT2A5D"] == "profile"
    assert inventory["GOLD:ZQ466RODIJIY33VZ2GWJR7SB"] == "profile"


def test_cross_notice_context_conflict_blocks_before_evaluation():
    n=dict(NOTICES[0]);cid=n['application_root']['children'][0]['children'][0]['condition_id']
    n['sections']={'COMMON_REQUIRED':[dict(section_id='bad',semantic_relation_status='REVIEW_SPECIFIED',root={
        'node_type':'CONDITION_REF','condition_id':cid,'object_id':'other'})]}
    r=evaluate_v4_notice(n,ATOMS,EVIDENCE,Profile(),today=TODAY)
    assert cid in r['preflight']['conflicting_ids']
    assert next(c for c in r['conditions'] if c['condition_id']==cid)['raw_predicate_status']==UNK


def test_parent_ast_negation_conflicting_with_section_polarity_is_blocked():
    n=dict(NOTICES[0])
    cid=n['application_root']['children'][0]['children'][0]['condition_id']
    n['application_root']={'node_type':'LOGICAL_GROUP','operator':'NOT','children':[{'node_type':'CONDITION_REF','condition_id':cid}]}
    n['sections']={'COMMON_REQUIRED':[dict(section_id='section',semantic_relation_status='REVIEW_SPECIFIED',
        root={'node_type':'CONDITION_REF','condition_id':cid})]}
    r=evaluate_v4_notice(n,ATOMS,EVIDENCE,Profile(),today=TODAY)
    assert cid in r['preflight']['conflicting_ids']
    assert r['gates']['ast_valid'] is False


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
    tax_section=next(s for s in r['sections'] if s['domain']=='COMMON_EXCLUSION'
                     and set(tax).issubset(set(s['condition_ids'])))
    assert tax_section['section_inverted'] is True
    assert tax_section['status']==INVERT[tax_section['raw_predicate_status']]
    assert all(parity==[0] for parity in tax_section['ancestor_not_parity'].values())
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
    original=ATOMS['V4A:D973FA531F0DA64E8DCA42BD']
    for strength,expected in [('hard','NOT_ELIGIBLE'),('soft','NEEDS_CHECK')]:
        atom=dict(original,track=None,domain='COMMON_REQUIRED',object_scope='ENTERPRISE',
                  strength=strength,strength_basis='REVIEWED_EXPLICIT')
        leaf=dict(node_type='CONDITION_REF',condition_id=atom['condition_id'])
        proof={'status':'INDEPENDENTLY_VERIFIED','review_id':'IR-1','reviewer_id':'reviewer-1',
               'scope':atom['applicability_scope'],'evidence':[{'source_id':original['evidence'][0]['chunk_id'],
                    'quote':original['evidence'][0]['evidence_quote']}]}
        n=dict(notice_id=atom['notice_id'],notice_label='SYN',application_root=leaf,track_roots={},
               root_relation_status='REVIEW_SPECIFIED_AND',sections={'COMMON_REQUIRED':[dict(section_id='s',root=leaf,
               scope=atom['applicability_scope'],object_scope=atom['object_scope'],semantic_relation_status='REVIEW_SPECIFIED',independently_required=True,
               independent_requirement_review=proof)]})
        r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(business_types=['OTHER']),today=TODAY,enterprise_id='E')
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
    atom=dict(ATOMS['V4A:D973FA531F0DA64E8DCA42BD'],track=None,domain='COMMON_REQUIRED')
    leaf=dict(node_type='CONDITION_REF',condition_id=atom['condition_id'])
    n=dict(version='synthetic-v1',notice_id=atom['notice_id'],notice_label='SYN',application_root=leaf,
           root_relation_status='REVIEW_SPECIFIED_AND',whole_notice_completeness_confirmed=True,
           sections={'COMMON_REQUIRED':[dict(section_id='required',root=leaf,semantic_relation_status='REVIEW_SPECIFIED')]})
    n['completeness_review']={'status':'INDEPENDENTLY_VERIFIED','review_id':'CR-1','reviewer_id':'reviewer-1',
        'notice_id':n['notice_id'],'scope':'whole_notice_application','condition_ids':[atom['condition_id']],
        'source_version':n['version'],'logic_version':_logic_version(n),
        'evidence':[{'source_id':atom['evidence'][0]['chunk_id'],'quote':atom['evidence'][0]['evidence_quote']}]}
    r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(business_types=[atom['value']]),today=TODAY)
    assert r['verdict']=='ELIGIBLE', (r['gates'],r['reasons'])
    r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(),today=TODAY)
    assert r['verdict']=='NEEDS_CHECK'
    for field,value in [('condition_ids',[]),('source_version','stale'),('logic_version','0'*64)]:
        bad=dict(n,completeness_review={**n['completeness_review'],field:value})
        assert evaluate_v4_notice(bad,{atom['condition_id']:atom},EVIDENCE,
            Profile(business_types=[atom['value']]),today=TODAY)['verdict']=='NEEDS_CHECK'


def test_exception_section_is_not_conjoined_as_an_ordinary_required_condition():
    atom=dict(ATOMS['V4A:D973FA531F0DA64E8DCA42BD'],track=None)
    leaf={'node_type':'CONDITION_REF','condition_id':atom['condition_id']}
    n=dict(notice_id=atom['notice_id'],notice_label='SYN',track_roots={},application_root=leaf,
           root_relation_status='REVIEW_SPECIFIED_AND',section_combination_status='REVIEW_SPECIFIED',
           section_combination_operator='AND',whole_notice_completeness_confirmed=True,
           completeness_review={'status':'INDEPENDENTLY_VERIFIED','review_id':'CR-1','reviewer_id':'reviewer-1',
                                'scope':'whole_notice_application','evidence':[{'source_id':'source-1','quote':'reviewed'}]},
           sections={'COMMON_REQUIRED':[dict(section_id='required',root=leaf,semantic_relation_status='REVIEW_SPECIFIED')],
                     'EXCEPTIONS':[dict(section_id='exception',root=leaf,semantic_relation_status='REVIEW_SPECIFIED')]})
    r=evaluate_v4_notice(n,{atom['condition_id']:atom},EVIDENCE,Profile(business_types=[atom['value']]),today=TODAY)
    assert r['section_eligibility_status']==SAT
    assert r['verdict']=='NEEDS_CHECK' and not r['gates']['exceptions_resolved']


def test_explicitly_linked_exception_overrides_only_its_reviewed_exclusion():
    notice_id='SYN:EXCEPTION-1'
    source='Applicant must be CORPORATION.'
    quote='CORPORATION'
    digest=hashlib.sha256(source.encode()).hexdigest()
    evidence={'source:1':{'notice_id':notice_id,'text':source,'content_hash':digest}}
    def atom(cid,domain,role):
        return {'condition_id':cid,'notice_id':notice_id,'field':'BUSINESS_TYPE','operator':'EQ','value':'CORPORATION',
            'domain':domain,'condition_role':role,'strength':'soft','strength_basis':'REVIEWED_EXPLICIT',
            'applicability_scope':'기업','evaluation_phase':'APPLICATION','fulfillment_phase':'APPLICATION',
            'requirement_kind':'CURRENT_STATE','provenance':[{'namespace':'FINAL_REVIEW'}],
            'engine_scalar_supported':True,'execution_blockers':[],
            'evidence':[{'chunk_id':'source:1','start_char':source.index(quote),'end_char':source.index(quote)+len(quote),
                'evidence_quote':quote,'text_sha256':digest,'coordinate_basis':'SECTION_UNICODE_CODE_POINT_END_EXCLUSIVE'}]}
    exclusion=atom('SYN:EXCLUDED','COMMON_EXCLUSION','EXCLUSION')
    required=atom('SYN:REQ','COMMON_REQUIRED','REQUIRED')
    exception=atom('SYN:EXCEPTION','EXCEPTIONS','EXCEPTION')
    def leaf(cid): return {'node_type':'CONDITION_REF','condition_id':cid}
    proof={'status':'INDEPENDENTLY_VERIFIED','review_id':'CR-1','reviewer_id':'reviewer-1',
           'scope':'whole_notice_application','evidence':[{'source_id':'source:1','quote':source},
               {'source_id':'source:1','quote':quote}]}
    app_root={'node_type':'LOGICAL_GROUP','operator':'AND','children':[leaf('SYN:REQ'),leaf('SYN:EXCLUDED')]}
    n=dict(version='synthetic-v1',notice_id=notice_id,notice_label='SYN',track_roots={},application_root=app_root,
           root_relation_status='REVIEW_SPECIFIED_AND',
           section_combination_status='REVIEW_SPECIFIED',section_combination_operator='AND',
           whole_notice_completeness_confirmed=True,completeness_review=proof,
           sections={'COMMON_REQUIRED':[dict(section_id='required',root=leaf('SYN:REQ'),semantic_relation_status='REVIEW_SPECIFIED')],
                     'COMMON_EXCLUSION':[dict(section_id='excluded',root=leaf(exclusion['condition_id']),semantic_relation_status='REVIEW_SPECIFIED')],
                     'EXCEPTIONS':[dict(section_id='exception',root=leaf('SYN:EXCEPTION'),semantic_relation_status='REVIEW_SPECIFIED',
                         exception_relation_status='REVIEW_SPECIFIED',exception_effect='OVERRIDE_EXCLUSION',
                         applies_to_section_id='excluded')]})
    atoms={a['condition_id']:a for a in (exclusion,required,exception)}
    proof.update(notice_id=notice_id,condition_ids=['SYN:REQ','SYN:EXCLUDED','SYN:EXCEPTION'],
        source_version=n['version'],logic_version=_logic_version(n))
    n['completeness_review']=proof
    r=evaluate_v4_notice(n,atoms,evidence,Profile(business_types=['CORPORATION']),today=TODAY)
    assert next(s for s in r['sections'] if s['section_id']=='excluded')['exception_applied']=='exception'
    assert r['section_eligibility_status']==SAT and r['verdict']=='ELIGIBLE', (r['gates'],r['reasons'])


def test_track_union_replacement_requires_exact_scope_and_reviewed_relation():
    from tools.graphrag.v4_notice_runner import _track_union_is_valid
    a={'node_type':'CONDITION_REF','condition_id':'A'}
    b={'node_type':'CONDITION_REF','condition_id':'B'}
    notice={'track_roots':{'A':a,'B':b},'integrated_track_union_root':{
        'node_type':'LOGICAL_GROUP','operator':'OR','children':[a,b]},
        'track_union_relation_status':'REVIEW_SPECIFIED','track_union_operator':'OR',
        'track_union_track_ids':['A','B']}
    assert _track_union_is_valid(notice)
    notice['track_union_operator']='AND'
    assert not _track_union_is_valid(notice)
    notice['track_union_operator']='OR'
    notice['track_union_track_ids']=['A']
    assert not _track_union_is_valid(notice)


def test_duplicate_sections_and_cross_domain_references_fail_preflight():
    n=dict(NOTICES[0])
    existing=n['sections']['COMMON_REQUIRED'][0]
    n['sections']['COMMON_EXCLUSION']=[dict(existing)]
    result=preflight(n,ATOMS)
    assert result['duplicate_section_ids']==[existing['section_id']]
    assert any('domain differs' in p['reason'] for p in result['problems'])


def test_preflight_does_not_require_explicitly_inactive_atoms():
    notice = NOTICES[0]
    inactive = {
        "condition_id": "SYN:RETIRED-ATOM",
        "notice_id": notice["notice_id"],
        "domain": "COMMON_REQUIRED",
        "active": False,
    }
    atoms = {**ATOMS, inactive["condition_id"]: inactive}
    result = preflight(notice, atoms)
    assert inactive["condition_id"] not in result["unreferenced_required_ids"]

    atoms[inactive["condition_id"]]["active"] = True
    result = preflight(notice, atoms)
    assert inactive["condition_id"] in result["unreferenced_required_ids"]


def test_unreviewed_section_and_root_omission_fail_closed():
    atom={**ATOMS['V4A:D973FA531F0DA64E8DCA42BD'],'track':None,'domain':'COMMON_REQUIRED'}
    leaf={'node_type':'CONDITION_REF','condition_id':atom['condition_id']}
    notice={'version':'synthetic-v1','notice_id':atom['notice_id'],'application_root':leaf,
        'root_relation_status':'REVIEW_SPECIFIED_AND','whole_notice_completeness_confirmed':True,
        'sections':{'COMMON_REQUIRED':[{'section_id':'required','root':leaf,'semantic_relation_status':'REVIEW_SPECIFIED'}]}}
    notice['completeness_review']={'status':'INDEPENDENTLY_VERIFIED','review_id':'CR-1','reviewer_id':'reviewer-1',
        'notice_id':notice['notice_id'],'scope':'whole_notice_application','condition_ids':[atom['condition_id']],
        'source_version':notice['version'],'logic_version':_logic_version(notice),
        'evidence':[{'source_id':atom['evidence'][0]['chunk_id'],'quote':atom['evidence'][0]['evidence_quote']}]}
    atoms={atom['condition_id']:atom}
    notice['sections']['COMMON_REQUIRED'].append({'section_id':'unreviewed','root':leaf,
        'semantic_relation_status':'UNREVIEWED'})
    notice['completeness_review']['logic_version']=_logic_version(notice)
    r=evaluate_v4_notice(notice,atoms,EVIDENCE,Profile(business_types=[atom['value']]),today=TODAY)
    assert not r['gates']['required_sections_reviewed']
    notice['sections']['COMMON_REQUIRED'].append({'section_id':'omitted-from-root',
        'root':{'node_type':'CONDITION_REF','condition_id':'MISSING:REQUIRED'},'semantic_relation_status':'REVIEW_SPECIFIED'})
    notice['completeness_review']['condition_ids'].append('MISSING:REQUIRED')
    notice['completeness_review']['logic_version']=_logic_version(notice)
    r=evaluate_v4_notice(notice,atoms,EVIDENCE,Profile(business_types=[atom['value']]),today=TODAY)
    assert not r['gates']['application_root_covers_sections']


@pytest.mark.parametrize(('valid_from','valid_until','fact_valid_until','reason'),[
    ('2026-01-01','2026-12-07','2026-12-31','certificate expired or not yet valid'),
    ('2026-01-01','2026-12-31','2026-12-07','fact validity does not cover reference date'),
])
def test_certificate_expiry_is_distinct_from_fact_trust_window(valid_from,valid_until,fact_valid_until,reason):
    profile=Profile(fact_contract={'facts':[dict(fact_id='certification.koita',value=True,state='PROVIDED',
        object_id='A',object_type='RESEARCH_ORG',as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION',
        issuer='KOITA',valid_from=valid_from,valid_until=valid_until,
        fact_valid_from='2026-01-01',fact_valid_until=fact_valid_until)]})
    status,message=compare_fact(profile,'certification.koita',True,notice_id='N',track_id=None,
        object_type='RESEARCH_ORG',object_id='A',today=TODAY,certificate=True,issuer='KOITA')
    assert status==UNK and reason in message


def test_c_reviewed_non_application_conditions_are_outside_application_roots():
    notices = {notice['notice_label']: notice for notice in NOTICES}

    def references(node):
        if node.get('node_type') == 'CONDITION_REF':
            return {node['condition_id']}
        return set().union(*(references(child) for child in node.get('children', [])))

    n01 = notices['N01']
    post_selection_ids = {f'V4A:{value}' for value in (
        'B5338F9DD5BE00567126D128', '478E8B449399B7F083B889D6',
        '3DA2ED161F771A1D2D30093B', 'EA6821E86EAAA82E85AB610F',
        'E519D7A88E12D0F5D78CC935',
    )}
    assert not any(references(entry['root']) & post_selection_ids
                   for entry in n01['sections'].get('EXCEPTIONS', []))
    assert any(references(entry['root']) == post_selection_ids
               for entry in n01['sections']['POST_SELECTION'])

    n09 = notices['N09']
    n09_post_ids = {f'V4A:{value}' for value in (
        '8FF844E169215E86E9F84060', 'BCC50C400039B3D7F3D127FC',
        '0E5F15830AA68B1064E9B969', 'E660452643110231A8B620ED',
    )}
    assert not (references(n09['application_root']) & n09_post_ids)
    assert any(references(entry['root']) == n09_post_ids
               for entry in n09['sections']['POST_SELECTION'])

    n07 = notices['N07']
    insurance_ids = {f'V4A:{value}' for value in (
        'F6C747B13F94C36BF7E9620E', 'BDD0B570ADB3868C80EB7DC0',
        '84A8548BD3BCF6474BB6AE8C', '00DC0F74485330C6A122255B',
        '177D74D4962A0645333F114B', 'D5292365A3524AEA706BF13F',
        '201FE2D8A7938968226C8B56',
    )}
    assert not (references(n07['application_root']) & insurance_ids)
    assert all(not (references(root) & insurance_ids) for root in n07['track_roots'].values())
    assert any(references(entry['root']) == insurance_ids
               for entry in n07['sections']['INSURANCE_SCOPE'])
