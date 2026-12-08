import csv, json, sys
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'tests'))
import test_remaining_attribute_evaluator as t
from tools.graphrag.remaining_attribute_evaluator import BINDINGS,evaluate_candidate
from tools.graphrag.profile_fact_bindings import PROFILE_FACT_BINDINGS
from tools.graphrag.object_fact_evaluator import PINS
from tools.graphrag.evaluator import Profile
OUT=Path(__file__).parent
mapping={r['condition_id']:r for r in csv.DictReader(open(ROOT/'outputs/profile_fact_evaluator_20261208/condition_fact_mapping_v2.csv',encoding='utf-8-sig'))}
blockers={}
for r in map(json.loads,open(ROOT/'outputs/v4_condition_integration_20261208/remaining_blockers.jsonl',encoding='utf8')):
    if r.get('condition_id'):blockers.setdefault(r['condition_id'],[]).append(r['blocker'])
before=set(PINS)|set(PROFILE_FACT_BINDINGS)
for cid,a in t.ATOMS.items():
    if a.get('field') in ['BUSINESS_TYPE','APPLICANT_TYPE'] and not a.get('execution_blockers') and a.get('engine_scalar_supported') and any(p.get('namespace')=='FINAL_REVIEW' for p in a['provenance']):before.add(cid)
patterns={'industry':['INDUSTRY','industry'], 'location':['LOCATION','location','region'], 'employment':['EMPLOYEE','employment','employee','\uace0\uc6a9','\uadfc\ub85c'], 'tax':['tax_arrears','\uccb4\ub0a9'],'age_type':['BUSINESS_AGE','BUSINESS_TYPE','business_age'], 'legal_succession':['legal_form','succession','\ubc95\uc778','\uac1c\uc778\uc0ac\uc5c5','\uc2b9\uacc4']}
records=[]
for cid,a in t.ATOMS.items():
    if a.get('domain') not in ['COMMON_REQUIRED','TRACK_REQUIRED','COMMON_EXCLUSION','TRACK_EXCLUSION']:continue
    joined=json.dumps([a.get('field'),a['predicate_text'],mapping.get(cid,{}).get('profile_fact_id','')],ensure_ascii=False)
    groups=[g for g,ps in patterns.items() if any(p in joined for p in ps)]
    if not groups:continue
    records.append(dict(condition_id=cid,notice_id=a['notice_id'],groups=groups,existing_supported=cid in before,new_binding=cid in BINDINGS,
        reason='supported server binding' if cid in BINDINGS else '; '.join(blockers.get(cid) or a.get('execution_blockers') or ['scope, reference date, taxonomy or legal definition requires review']),
        mapping_present=cid in mapping,source_evidence=a['evidence']))
summary={g:dict(total=sum(g in r['groups'] for r in records),previous_supported=sum(g in r['groups'] and r['existing_supported'] for r in records),
    unsupported_candidates=sum(g in r['groups'] and not r['existing_supported'] for r in records),
    new_supported=sum(g in r['groups'] and r['new_binding'] and not r['existing_supported'] for r in records),
    blocker_counts=dict(Counter(r['reason'] for r in records if g in r['groups'] and not r['existing_supported'] and not r['new_binding']))) for g in patterns}
(OUT/'priority_analysis.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
for name,rs in [('candidate_inventory',records),('remaining_blockers',[r for r in records if not r['existing_supported'] and not r['new_binding']])]:
    (OUT/(name+'.jsonl')).write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rs),encoding='utf8')
results=[]
for cid,b in BINDINGS.items():
    a=t.ATOMS[cid]
    for state in ['match','mismatch','missing']:
        v=b['expected']
        if state=='mismatch':v=not v if type(v)is bool else {'CORPORATION':'INDIVIDUAL_BUSINESS','INDIVIDUAL_BUSINESS':'CORPORATION','IN_PROGRESS':'NOT_STARTED','INTENDED':'NOT_INTENDED'}[v]
        f=dict(fact_id=b['fact_id'],value=v,state='PROVIDED',object_id='E',object_type='ENTERPRISE',as_of=t.TODAY.isoformat(),source_kind='APPLICANT_DECLARATION',code_system='KR_LEGAL_FORM_V1')
        p=Profile(fact_contract={'facts':[] if state=='missing' else [f],'track_selections':[dict(notice_id=a['notice_id'],track_id=a['track'],state='PROVIDED')] if a.get('track') else []})
        results.append(dict(scenario=state,source_evidence=a['evidence'],**evaluate_candidate(a,t.EVIDENCE,p,enterprise_id='E',today=t.TODAY)))
(OUT/'actual_candidate_results.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in results),encoding='utf8')
print(json.dumps(summary,ensure_ascii=True))
