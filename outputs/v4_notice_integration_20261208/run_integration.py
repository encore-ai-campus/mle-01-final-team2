"""Reproducible read-only notice validation; synthetic profiles are explicit."""
import csv
import hashlib
import json
from pathlib import Path
import sys
from datetime import date
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.graphrag.evaluator import Profile, SAT, UNSAT, UNK
from tools.graphrag.v4_track_runner import index_atoms, load_evidence_index
from tools.graphrag.v4_notice_runner import evaluate_v4_notice,binding_inventory
from tools.graphrag.gold_bridge import _refs
from tools.graphrag.object_fact_evaluator import SITE_IDS, ORG_IDS
from tools.graphrag.remaining_attribute_evaluator import BINDINGS
OUT=Path(__file__).parent
TODAY=date(2026,12,8)
V4=ROOT/'outputs/v4_condition_integration_20261208'
SOURCE=ROOT/'outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl'


def fact(fid,value,object_id='E',object_type='ENTERPRISE',**kwargs):
    return dict(fact_id=fid,value=value,state='PROVIDED',object_id=object_id,object_type=object_type,
                as_of=TODAY.isoformat(),source_kind='APPLICANT_DECLARATION',**kwargs)


def main():
    atoms=index_atoms(map(json.loads,(V4/'v4_atomic_conditions.jsonl').read_text(encoding='utf8').splitlines()))
    notices=list(map(json.loads,(V4/'v4_notice_logic.jsonl').read_text(encoding='utf8').splitlines()))
    evidence=load_evidence_index(SOURCE)
    results=[]
    def execute(notice,label,profile,**kwargs):
        r=evaluate_v4_notice(notice,atoms,evidence,profile,today=TODAY,**kwargs)
        results.append(dict(scenario=label,synthetic_profile=True,**r))
    for notice in notices:
        execute(notice,'baseline_missing',Profile())
        for track in notice.get('track_roots',{}):
            facts=[]
            for cid,b in BINDINGS.items():
                if atoms[cid]['notice_id']==notice['notice_id']:
                    facts.append(fact(b['fact_id'],b['expected'],code_system='KR_LEGAL_FORM_V1'))
            p=Profile(business_types=['\uc911\uacac\uae30\uc5c5'],fact_contract={'facts':facts,'track_selections':[
                dict(notice_id=notice['notice_id'],track_id=track,state='PROVIDED')]})
            execute(notice,'selected:'+track,p,enterprise_id='E')
    by_label={n['notice_label']:n for n in notices}
    for area in (499,500,501):
        facts=[fact('enterprise.manufacturing',True),fact('business_site.enterprise_id','E','A','FACTORY'),
               fact('business_site.factory_registration',False,'A','FACTORY'),
               fact('business_site.manufacturing_area',area,'A','FACTORY',unit='M2'),
               fact('business_site.building_use','FACTORY','A','FACTORY')]
        execute(by_label['N02'],'factory_area:'+str(area),Profile(fact_contract={'facts':facts}),enterprise_id='E',factory_id='A')
    n=by_label['N11'];track=atoms[ORG_IDS[0]]['track']
    for variant in ('valid','expired','cross_object','no_affiliation'):
        facts=[fact('research_org.kind','RESEARCH_INSTITUTE','A','RESEARCH_ORG'),
               fact('certification.koita',True,'B' if variant=='cross_object' else 'A','RESEARCH_ORG',issuer='KOITA',
                    valid_from='2026-01-01',valid_until='2026-12-07' if variant=='expired' else '2026-12-31')]
        if variant!='no_affiliation':facts.append(fact('research_org.enterprise_id','E','A','RESEARCH_ORG'))
        p=Profile(fact_contract={'facts':facts,'track_selections':[dict(notice_id=n['notice_id'],track_id=track,state='PROVIDED')]})
        execute(n,'research:'+variant,p,enterprise_id='E',research_org_id='A')
    tax_notices={atoms[cid]['notice_id'] for cid,b in BINDINGS.items() if b['fact_id'].startswith('enterprise.tax_arrears')}
    for label in (n['notice_label'] for n in notices if n['notice_id'] in tax_notices):
        n=by_label[label]
        for national,local in ((False,False),(True,False),(False,True),(True,True),(None,False)):
            facts=[fact('enterprise.tax_arrears.'+suffix,value) for suffix,value in [('national',national),('local',local)] if value is not None]
            execute(n,f'tax:{national}:{local}',Profile(fact_contract={'facts':facts}),enterprise_id='E')
    for progress,intent in [('IN_PROGRESS','NOT_INTENDED'),('NOT_STARTED','INTENDED'),('NOT_STARTED','NOT_INTENDED')]:
        facts=[fact('enterprise.succession_status',progress),fact('enterprise.succession_intent',intent)]
        execute(by_label['N04'],f'succession:{progress}:{intent}',Profile(business_types=['\uc911\uc18c\uae30\uc5c5'],sme_status='certified',fact_contract={'facts':facts}),enterprise_id='E')
    from tools.graphrag.profile_fact_bindings import PROFILE_FACT_BINDINGS
    for cid,b in PROFILE_FACT_BINDINGS.items():
        n=next(n for n in notices if n['notice_id']==b['notice_id'])
        for value in ('ACTIVE','SUSPENDED','CLOSED',None):
            facts=[] if value is None else [fact(b['fact_id'],value)]
            for f in facts:f['source_kind']='GOVERNMENT_VERIFICATION'
            p=Profile(fact_contract={'facts':facts},verified_fact_hashes=frozenset(hashlib.sha256(json.dumps(f,sort_keys=True,default=str).encode()).hexdigest() for f in facts))
            execute(n,'operating:'+str(value),p,enterprise_id='E')
    for cid,b in BINDINGS.items():
        if b['fact_id']!='enterprise.legal_form': continue
        n=next(n for n in notices if n['notice_id']==atoms[cid]['notice_id'])
        for value in ('CORPORATION','INDIVIDUAL_BUSINESS',None):
            facts=[] if value is None else [fact(b['fact_id'],value,code_system='KR_LEGAL_FORM_V1')]
            execute(n,'legal:'+str(value),Profile(fact_contract={'facts':facts}),enterprise_id='E')
    (OUT/'notice_execution_results.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in results),encoding='utf8')
    baselines=[r for r in results if r['scenario']=='baseline_missing']
    fields=['notice_label','verdict','referenced_count','executed_count','unknown_count','unreferenced_count','reasons'] + list(baselines[0]['gates'])
    with (OUT/'completeness_matrix.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for r in baselines:
            writer.writerow(dict(notice_label=r['notice_label'],verdict=r['verdict'],referenced_count=len(r['preflight']['referenced_ids']),
                executed_count=len(r['integrated_executed_ids']),unknown_count=len(r['unknown_ids']),unreferenced_count=len(r['preflight']['unreferenced_required_ids']),reasons=';'.join(r['reasons']),**r['gates']))
    root_ids={cid for n in notices for cid in _refs(n['application_root'])}
    old_rows=list(map(json.loads,(V4/'remaining_blockers.jsonl').read_text(encoding='utf8').splitlines()))
    old_blocked={r['condition_id'] for r in old_rows if r.get('condition_id') in root_ids and r.get('development_required')}
    registry=binding_inventory()
    # Use executable invocation support, independently of input satisfaction.
    invoked={cid for r in results for cid in r['integrated_executed_ids']}
    resolved={c['condition_id'] for r in results for c in r['conditions'] if c.get('raw_predicate_status') in (SAT,UNSAT)}
    conflicts={cid for r in baselines for cid in r['preflight']['conflicting_ids']}
    remaining=old_blocked-invoked
    comparison=dict(baseline_root_reference_count=len(root_ids),baseline_development_blocked_count=len(old_blocked),
        binding_ids=sorted(registry),binding_count=len(registry),integrated_invoked_ids=sorted(invoked),
        integrated_invoked_count=len(invoked),resolved_input_ids=sorted(resolved),resolved_input_count=len(resolved),
        binding_capability_resolved_blocked_ids=sorted(old_blocked & invoked),remaining_development_blocked_ids=sorted(remaining),
        context_conflict_ids=sorted(conflicts),new_context_blocked_ids=sorted(conflicts-old_blocked),
        original_reference_ids=sorted(root_ids),scenario_count=len(results),notice_count=len(notices),
        verdict_counts={v:sum(r['verdict']==v for r in results) for v in ('ELIGIBLE','NOT_ELIGIBLE','NEEDS_CHECK')})
    (OUT/'coverage_comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf8')
    unresolved=[]
    for r in baselines:
        for c in r['conditions']:
            if c['raw_predicate_status']==UNK:
                unresolved.append(dict(notice_label=r['notice_label'],condition_id=c['condition_id'],reason=c['reason'],evidence=c['evidence'],resolved_in_synthetic_scenario=c['condition_id'] in resolved))
        for cid in r['preflight']['unreferenced_required_ids']:
            unresolved.append(dict(notice_label=r['notice_label'],condition_id=cid,reason='required atom outside all application roots',evidence=atoms[cid]['evidence']))
    already={r['condition_id'] for r in unresolved}
    for cid in sorted(remaining | conflicts):
        if cid not in already:
            a=atoms.get(cid,{})
            reasons=[r.get('blocker') for r in old_rows if r.get('condition_id')==cid]
            unresolved.append(dict(condition_id=cid,notice_id=a.get('notice_id'),
                reason='; '.join(reasons or ['same ID context conflict' if cid in conflicts else 'runtime unsupported']),
                evidence=a.get('evidence'),evaluation_scope='not selected in baseline; preserved development blocker'))
    (OUT/'remaining_blockers.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in unresolved),encoding='utf8')
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (V4/'v4_atomic_conditions.jsonl',V4/'v4_notice_logic.jsonl',V4/'remaining_blockers.jsonl',SOURCE)}
    (OUT/'input_hashes.json').write_text(json.dumps(hashes,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in comparison.items() if not isinstance(v,list)},ensure_ascii=True))


if __name__=='__main__': main()
