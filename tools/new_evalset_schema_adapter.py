"""Evaluation-only v3 adapter. Never grants review or execution approval."""
from __future__ import annotations
import base64
import copy
import csv
import hashlib
import json
import re
from dataclasses import fields
from pathlib import Path
import sys
import jsonschema
from referencing import Registry, Resource

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from graphrag.evaluator import Profile
V3=ROOT/'data/eval/new_three_value_review_v3_20261207'
V2=ROOT/'data/eval/new_three_value_review_v2_20261207'
OUT=ROOT/'data/eval/new_three_value_adapter_draft_20261207'

# Source-review proposals, never extractor rules or approved predicates.
SUPPORTED_PROPOSALS={
 'N01-C05':('BUSINESS_TYPE','IN',['대기업 프랜차이즈','중견기업 프랜차이즈']),
 'N01-C07':('QUALITATIVE_QUALIFICATION',None,None),
 'N01-C08':('FINANCIAL_STATUS',None,None),
 'N02-C06':('PARTICIPATION_HISTORY',None,None),
 'N02-C07':('QUALITATIVE_QUALIFICATION',None,None),
 'N03-C03':('FINANCIAL_STATUS',None,None),
 'N03-C04':('PARTICIPATION_HISTORY',None,None),
 'N04-C02':('BUSINESS_TYPE',None,None),
 'N08-C04':('QUALITATIVE_QUALIFICATION',None,None),
 'N09-C05':(None,None,None),
 'N10-C01':('APPLICANT_TYPE','IN',['모범 중소기업인','모범 근로자','중소기업 육성공로자']),
 'N10-C02':('APPLICANT_TYPE','IN',['중소기업 협동조합','중소기업 관련단체','기관']),
}

def read(p):return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def stable_gold_id(atom_id):return 'GOLD:'+base64.b32encode(hashlib.sha256(atom_id.encode()).digest()).decode()[:24]

def validators():
    schemas=[json.loads(p.read_text(encoding='utf-8')) for p in (ROOT/'schemas/conditions').glob('*.schema.json')]
    registry=Registry().with_resources((s['$id'],Resource.from_contents(s)) for s in schemas if '$id' in s)
    common=next(s for s in schemas if s.get('$id')=='urn:mle-team2:support-conditions:v1.1:common')
    gold=next(s for s in schemas if s.get('$id')=='urn:mle-team2:support-conditions:v1.1:gold-review')
    def make(ref):return jsonschema.Draft202012Validator({'$ref':ref},registry=registry,format_checker=jsonschema.FormatChecker())
    return {'condition':make(common['$id']+'#/$defs/condition'),'gold':make(gold['$id']+'#/$defs/goldCondition'),'ast':make(common['$id']+'#/$defs/logicalExpression')}

def value_type(v):
    if v is None:return 'UNKNOWN'
    if isinstance(v,bool):return 'BOOLEAN'
    if isinstance(v,(int,float)):return 'NUMBER'
    if isinstance(v,str):return 'STRING'
    if isinstance(v,list):return 'ARRAY'
    if isinstance(v,dict):return 'OBJECT'
    raise ValueError('Unsupported value type')

def adapt_atom(atom,sections):
    """Return independent Gold and operational-condition results plus field holds."""
    a=copy.deepcopy(atom); holds=[]; evidence=[]; adjustments=[]
    # Unit mapping is lexical and requires evidence, not the field name alone.
    if a.get('unit') is None and isinstance(a.get('value'),(int,float)) and not isinstance(a.get('value'),bool):
        q=a.get('source_quote','');v=a['value']
        if a.get('field')=='BUSINESS_AGE' and re.search(rf'(?<!\d){re.escape(str(v))}\s*년',q):
            a['unit']='YEAR';adjustments.append('Explicit year unit in source quote')
    for ev in a.get('evidence',[]):
        text=sections.get(ev.get('chunk_id'))
        s,e=ev.get('start_char'),ev.get('end_char')
        q=ev.get('evidence_quote',a.get('source_quote'))
        if text is None or not isinstance(s,int) or not isinstance(e,int) or s<0 or e<=s or e>len(text) or text[s:e]!=q:
            holds.append({'field':'evidence','reason':'ROUND_TRIP_FAILED','reference':ev});continue
        evidence.append(dict(role='PRIMARY' if not evidence else 'SUPPORTING',source_field='text',start_char=s,end_char=e,evidence_text=q,document_id=ev['chunk_id'],evidence_id=None))
    if not evidence:return {'gold':None,'condition':None,'holds':holds+[dict(field='evidence',reason='NO_EXACT_EVIDENCE')],'source':a}
    first=evidence[0];vt=value_type(a.get('value'))
    # NULL/UNKNOWN is supported in the Gold contract; never turn it into true.
    base=dict(condition_type=a['condition_type'],field=a.get('field'),operator=a.get('operator'),value=a.get('value'),value_type=vt,unit=a.get('unit'),raw_text=first['evidence_text'],review_status='UNREVIEWED',structure_capable=a.get('operator') is not None and a.get('value') is not None,facts_sufficient=False,evaluation_phase='UNKNOWN',fulfillment_phase=a.get('fulfillment_phase','UNKNOWN'),requirement_kind=a.get('requirement_kind','UNKNOWN'),temporal_constraint=None,evidence_references=evidence,external_reference=None)
    gold=dict(**base,gold_condition_id=stable_gold_id(a['atomic_condition_id']),category=a.get('attribute'),applicability_scope=a.get('applicability_scope'),reference_date=a.get('reference_date'),reference_date_type='SPECIFIC_DATE' if a.get('reference_date') else 'UNKNOWN',source_field='text',evidence_reference=dict(start_char=first['start_char'],end_char=first['end_char']),source_completeness='PARTIAL',decision_possible=False,review_comment='AI adapter draft; source-specific semantics and temporal/logic interpretation UNREVIEWED',matched_candidate_ids=[])
    fixed=a.get('reference_date');q=a.get('source_quote','')
    fixed_in_quote=False
    if fixed:
        from datetime import date
        d=date.fromisoformat(fixed)
        fixed_in_quote=bool(re.search(rf'(?:{d.year}|[‘\u2019\']{str(d.year)[2:]})\s*[.\-/]\s*0?{d.month}\s*[.\-/]\s*0?{d.day}(?!\d)',q))
    if (a.get('reference_date_text') and not fixed_in_quote) or a.get('requirement_kind') in {'FUTURE_FEASIBILITY','FULFILLMENT_OBLIGATION'}:holds.append(dict(field='temporal_constraint',reason='TEMPORAL_SEMANTICS_UNRESOLVED'))
    if a.get('operator') is None:holds.append(dict(field='operator',reason='SEMANTIC_MAPPING_UNRESOLVED'))
    if a.get('schema_limitations'):holds.append(dict(field='field',reason='SOURCE_SCHEMA_LIMITATIONS_RETAINED'))
    # The common condition contract has no applicability_scope. Keep the sidecar
    # and withhold condition conversion rather than discard this qualification.
    scope=a.get('applicability_scope')
    generic_location=a.get('field')=='BUSINESS_LOCATION' and scope in {'사업장','신청 대상 사업장'}
    if generic_location:adjustments.append('BUSINESS_LOCATION already denotes generic business location; original scope retained in sidecar')
    if scope not in {None,'기업','신청인'} and not generic_location:holds.append(dict(field='applicability_scope',reason='ROLE_OR_UNIT_SCOPE_NOT_REPRESENTABLE_WITHOUT_MAPPING'))
    if a.get('operator') in {'EXISTS','NOT_EXISTS'} and a.get('value') is not None:holds.append(dict(field='value',reason='EXISTS_REQUIRES_NULL_BUT_SOURCE_NAMES_CERTIFICATION'))
    if isinstance(a.get('value'),(int,float)) and not isinstance(a.get('value'),bool) and a.get('unit') is None:holds.append(dict(field='unit',reason='QUANTITATIVE_UNIT_NOT_STRUCTURED'))
    condition=None
    if not holds:
        condition=dict(**base,schema_version='1.1',condition_id=a['atomic_condition_id'],notice_id=a['notice_id'],category_id=a['attribute'],reference_date=dict(value=a.get('reference_date'),date_type='SPECIFIC_DATE' if a.get('reference_date') else 'UNKNOWN',precision='DATE' if a.get('reference_date') else 'UNKNOWN',basis=None,source_field=None),source=dict(source_system=a['notice_id'].split(':')[0],source_kind='CHUNK',source_field='text',normalized_path=None,evidence_id=None,chunk_ids=[first['document_id']],location=dict(start_char=first['start_char'],end_char=first['end_char']),observed_value_status='AVAILABLE',evidence_text=first['evidence_text']),availability_status='AVAILABLE',completeness_status='PARTIAL',confidence=None,search_eligible=False,search_reason='UNKNOWN',decision_eligible=False,logic_relation_status='UNRESOLVED',qualifiers=[],benefit=None)
    return dict(gold=gold,condition=condition,holds=holds,source=copy.deepcopy(atom),mapped_draft=a,adjustments=adjustments)

def adapt_ast(node_id,nodes,condition_ids,visiting=()):
    if node_id in visiting:raise ValueError('AST_CYCLE')
    if node_id not in nodes:raise ValueError('AST_REFERENCE_MISSING')
    n=nodes[node_id];kids=[]
    for ch in n['children']:
        if 'condition_ref' in ch:
            if ch['condition_ref'] not in condition_ids:raise ValueError('CONDITION_WITHHELD:'+ch['condition_ref'])
            kids.append(dict(node_type='CONDITION_REF',condition_id=ch['condition_ref']))
        else:kids.append(adapt_ast(ch['logic_ref'],nodes,condition_ids,visiting+(node_id,)))
    if not kids:raise ValueError('EMPTY_POLICY_NODE')
    # AND(x) / OR(x) equals x, including UNKNOWN; source tree stays in v3.
    if n['operator'] in {'AND','OR'} and len(kids)==1:return kids[0]
    return dict(node_type='LOGICAL_GROUP',group_id=node_id,operator=n['operator'],children=kids,review_status='UNREVIEWED',evidence=None)

def adapt_profile(row):
    p=copy.deepcopy(row['engine_profile_draft']); allowed={f.name for f in fields(Profile)}
    if set(p)-allowed:raise ValueError('UNKNOWN_PROFILE_FIELDS')
    # Dataclass constructor is not runtime type validation.
    string_keys={'region','sme_status','sme_cert_valid_until','business_start_date','birth_date'}
    numeric={'business_age_years','founder_age','employees','revenue_krw'}
    for k,v in p.items():
        if v is None:continue
        if k in string_keys and not isinstance(v,str):raise ValueError('PROFILE_TYPE:'+k)
        if k in numeric and (isinstance(v,bool) or not isinstance(v,(int,float))):raise ValueError('PROFILE_TYPE:'+k)
        if k=='pre_founder' and not isinstance(v,bool):raise ValueError('PROFILE_TYPE:'+k)
        if k in {'business_types','certifications'} and (not isinstance(v,list) or not all(isinstance(x,str) for x in v)):raise ValueError('PROFILE_TYPE:'+k)
        if k=='applicant_type' and not (isinstance(v,str) or isinstance(v,list) and all(isinstance(x,str) for x in v)):raise ValueError('PROFILE_TYPE:'+k)
        if k=='sme_facts' and not isinstance(v,dict):raise ValueError('PROFILE_TYPE:'+k)
        if k in {'business_start_date','birth_date','sme_cert_valid_until'}:jsonschema.FormatChecker().check(v,'date')
    Profile(**p)
    return p

def ast_blockers(node_id,nodes,condition_ids,path=()):
    """Collect all referenced holds, keeping root attribution for diagnostics."""
    if node_id in path:return ['AST_CYCLE:'+node_id]
    if node_id not in nodes:return ['AST_REFERENCE_MISSING:'+node_id]
    n=nodes[node_id];reasons=[]
    if not n['children']:reasons.append('EMPTY_POLICY_NODE:'+node_id)
    for ch in n['children']:
        if 'condition_ref' in ch:
            if ch['condition_ref'] not in condition_ids:reasons.append('CONDITION_WITHHELD:'+ch['condition_ref'])
        else:reasons.extend(ast_blockers(ch['logic_ref'],nodes,condition_ids,path+(node_id,)))
    return sorted(set(reasons))

def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    inputs=[p for p in V3.iterdir() if p.is_file()]+[V2/'input_sections.jsonl',V2/'input_chunks.jsonl']
    protected={p:digest(p) for p in inputs}
    sections={s['청크 ID']:s['수집된 원문 그대로'] for s in read(V2/'input_sections.jsonl')}
    atoms=read(V3/'new_evalset_atomic_conditions_draft.jsonl');trees=read(V3/'new_evalset_logic_draft.jsonl');vs=validators()
    conversions=[];conditions=[];golds=[];failures=[];mapping=[]
    def check(kind,record,rid):
        errors=list(vs[kind].iter_errors(record))
        failures.extend(dict(record_id=rid,stage=kind,field='/'.join(map(str,e.absolute_path)),reason=e.message,review_status='UNREVIEWED') for e in errors)
        return not errors
    for a in atoms:
        result=adapt_atom(a,sections);rid=a['atomic_condition_id']; conversions.append(dict(atomic_condition_id=rid,**result))
        gold_ok=result['gold'] is not None and check('gold',result['gold'],rid)
        if gold_ok:golds.append(result['gold'])
        if result['condition'] and check('condition',result['condition'],rid):conditions.append(result['condition'])
        failures.extend(dict(record_id=rid,stage='semantic_hold',field=h['field'],reason=h['reason'],review_status='UNREVIEWED') for h in result['holds'])
        mapping.append(dict(atomic_condition_id=rid,source_condition_id=a['source_condition_id'],gold_condition_id=stable_gold_id(rid),notice_id=a['notice_id'],scope=a.get('applicability_scope'),gold_format_ready=gold_ok,execution_approved=False,review_status='UNREVIEWED'))
    ast=[];nodes={t['logic_id']:t for t in trees};allowed={c['condition_id'] for c in conditions}
    for t in trees:
        try:
            converted=adapt_ast(t['logic_id'],nodes,allowed)
            if check('ast',converted,t['logic_id']):ast.append(converted)
        except ValueError as e:
            for reason in ast_blockers(t['logic_id'],nodes,allowed) or [str(e)]:
                failures.append(dict(record_id=t['logic_id'],stage='ast_hold',field='children',reason=reason,review_status='UNREVIEWED'))
    profiles=[]
    for row in read(V3/'new_evalset_profiles_typed_draft.jsonl'):
        try:profiles.append(dict(profile_id=row['profile_id'],profile=adapt_profile(row),source=row,review_status='UNREVIEWED'))
        except (ValueError,jsonschema.exceptions.FormatError) as e:failures.append(dict(record_id=row['profile_id'],stage='profile',field='profile',reason=str(e),review_status='UNREVIEWED'))
    # No schema-backed verdict packet can be approved while roots are withheld.
    verdicts=[dict(source=v,conversion_status='WITHHELD_NOTICE_LOGIC_AND_REVIEW',review_status='UNREVIEWED',evaluation_hold=True) for v in read(V3/'new_evalset_verdict_review_proposals.jsonl')]
    for name,rows in [('conditions.jsonl',conditions),('gold_conditions.jsonl',golds),('logic.jsonl',ast),('profiles.jsonl',profiles),('verdict_cases_hold.jsonl',verdicts),('conversion_results.jsonl',conversions),('id_mapping.jsonl',mapping),('conversion_failures_and_holds.jsonl',failures)]:
        (out/name).write_text(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True)+'\n' for r in rows),encoding='utf-8')
    triage=list(csv.DictReader((V3/'new_evalset_blocker_triage.csv').open(encoding='utf-8-sig')))
    supported=[r for r in triage if r['semantic_class']=='EXISTING_SCHEMA_SUPPORTED']
    # Sidecar proposal only: these twelve source conditions remain in Gold with
    # null operator/value until source semantics are adjudicated.
    proposals=[]
    for r in supported:
        cid=r['record_id'];field,op,value=SUPPORTED_PROPOSALS[cid]
        proposals.append(dict(source_condition_id=cid,classification=r['semantic_class'],field=field,operator=op,value=value,logic_status='UNRESOLVED',proposal_status='SOURCE_REVIEW_ONLY_NOT_APPLIED',missing_information='분기/범위/기준일/이력 및 정성 사실은 원문·프로필 검수 필요',policy_only=cid=='N09-C05',source_atoms=[a for a in atoms if a['source_condition_id']==cid],review_status='UNREVIEWED'))
    (out/'semantic_mapping_12_review.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in proposals),encoding='utf-8')
    contract='''# Evaluation adapter input contract and validation scope

- condition: condition-common-v1.1 $defs/condition (all required fields, local refs and formats validated).
- Gold: condition-gold-review-v1.1 $defs/goldCondition. Deterministic GOLD ID derives from atomic ID; id_mapping retains original/source IDs. UNKNOWN values remain null. Schema validity never grants decision_possible.
- AST: common-v1.1 logicalExpression. logic_ref is recursively expanded; missing/withheld leaves, cycles and empty policy nodes are held. Singleton AND/OR is reduced to its identical child; UNRESOLVED stays UNRESOLVED. Only available operational condition IDs may be referenced. No track or exception is inferred. Source trees remain in v3.
- Profile: actual engine Profile dataclass; no standalone operational JSON Schema exists in this adapter contract. Explicit field/type/date checks plus constructor validation are performed. The output is a review envelope; only its profile member matches Profile kwargs. Source-only industry/legal-form/tax facts remain in the source sidecar. None remains UNKNOWN.
- Verdict evaluation: evaluate_reviewed_verdicts.py expects frozen packet, assignments, user-confirmation provenance and expected overall in ELIGIBLE/NOT_ELIGIBLE/NEEDS_CHECK. v3 proposals do not supply verified full packet provenance or executable notice roots. All 60 cases remain held; no approval record is fabricated.

## Field mapping and safety

schema_version=1.1 is the target format identifier, not a source claim. Source is a fixed section/CHUNK with local codepoint offsets, not whole-notice coordinates. Source availability means evidence text present; completeness is PARTIAL because only provided sections are frozen. Gold/condition review is UNREVIEWED; decision/search are disabled. Unknown confidence, dates, units and external references are not fabricated. All original atoms including operator/value/scope, references, limitations and temporal text are preserved in conversion_results; failed conversions are not dropped from that ledger.

The condition contract has no applicability_scope field. Non-generic roles are held rather than merged into field semantics. EXISTS with a named certification conflicts with required null value in the common condition contract and is held rather than losing the certification. Missing numeric units and temporal constraints also cause a hold. Gold drafts retain scopes and values but are not executable predicates. For future obligations, unstructured temporal semantics remain held even when Gold shape validates.

32 semantic cases: twelve source mapping proposals are separate and not automatically applied; thirteen qualitative cases retain null semantics and human review; seven external-evidence cases remain unconfirmed. N09-C05 policy has no atom and is not recreated as eligibility. N02/N08 remain HOLD. N17-C05 lacks exact evidence and full exclusion list and is held.

No complete notice root is approved. Schema-valid local AST nodes do not prove correct track, exception, exclusion or future-obligation semantics. The adapter emits no engine predictions or official scores. Existing input reproducibility failures are not repaired, skipped or hidden by this adapter.

## Verification

Synthetic tests cover full condition/Gold/AST validation, evidence mismatch, missing semantic values, role/unit holds, certification loss prevention, cycles/missing references/singletons, Profile types and deterministic IDs. Actual outputs are checked against the whole schemas, not property projections. A second conversion in a temporary directory was compared by output hashes. Original v3 and fixed source hashes are checked before/after. Original input/evaluator/extractor/schema files are read only.
'''
    (out/'adapter_contract_and_validation.md').write_text(contract,encoding='utf-8')
    assert len({c['condition_id'] for c in conditions})==len(conditions)
    assert len({g['gold_condition_id'] for g in golds})==len(golds)
    assert len({p['profile_id'] for p in profiles})==len(profiles)
    generated={'conditions.jsonl','gold_conditions.jsonl','logic.jsonl','profiles.jsonl','verdict_cases_hold.jsonl','conversion_results.jsonl','id_mapping.jsonl','conversion_failures_and_holds.jsonl','semantic_mapping_12_review.jsonl','adapter_contract_and_validation.md'}
    summary=dict(input_atoms=len(atoms),condition_schema_pass=len(conditions),gold_schema_pass=len(golds),ast_schema_pass=len(ast),input_ast=len(trees),profiles_type_checked=len(profiles),failure_and_hold_rows=len(failures),official_evaluation_approved=False,review_status='UNREVIEWED',input_hashes={str(p.relative_to(ROOT)):h for p,h in protected.items()},schema_hashes={str(p.relative_to(ROOT)):digest(p) for p in (ROOT/'schemas/conditions').glob('*.schema.json')},output_hashes={name:digest(out/name) for name in sorted(generated)})
    assert all(digest(p)==h for p,h in protected.items())
    (out/'validation_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,sort_keys=True),encoding='utf-8')
    return summary

if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False))
