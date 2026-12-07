"""Normalize human-reviewed candidate semantics, never extraction rules or scores.

Rules inspect review language and value types, never notice/condition IDs.
Object-valued descriptive predicates are valid Gold review values, not executable
engine facts. All unresolved truth, tracks and external criteria stay explicit.
"""
from __future__ import annotations
import copy
import csv
import hashlib
import itertools
import json
import re
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.new_evalset_schema_adapter import stable_gold_id,validators
SOURCE=ROOT/'outputs/condition_gold_normalization_candidates_20261207'
OUT=ROOT/'outputs/condition_gold_normalization_candidates_v2_20261207'

def read(p):
    with p.open(encoding='utf-8') as f:return [json.loads(s) for s in f if s.strip()]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def value_predicate(text,reason):
    # Parent instruction belongs to the sidecar, not every leaf's value.
    return dict(kind='REVIEWED_DESCRIPTIVE_PREDICATE',predicate_text=text.strip(),truth_value=None)

def parse_formula(text):
    """Parse explicit uppercase review operators and grouping; no implied AND."""
    tokens=[t.strip() for t in re.split(r'(\(|\)|\bAND\b|\bOR\b|\bNOT\b)',text) if t.strip()]
    at=0
    def factor():
        nonlocal at
        if at>=len(tokens):raise ValueError('MISSING_OPERAND')
        t=tokens[at];at+=1
        if t=='NOT':return {'operator':'NOT','children':[factor()]}
        if t=='(':
            result=expression()
            if at>=len(tokens) or tokens[at]!=')':raise ValueError('UNBALANCED')
            at+=1;return result
        if t in {'AND','OR',')'}:raise ValueError('INVALID_OPERAND')
        return {'predicate_text':t}
    def conjunction():
        nonlocal at
        result=factor()
        while at<len(tokens) and tokens[at]=='AND':
            at+=1;result={'operator':'AND','children':[result,factor()]}
        return result
    def expression():
        nonlocal at
        result=conjunction()
        while at<len(tokens) and tokens[at]=='OR':
            at+=1;result={'operator':'OR','children':[result,conjunction()]}
        return result
    result=expression()
    if at!=len(tokens):raise ValueError('TRAILING_TOKENS')
    return result

def review_formula(reason):
    """Only explicit review formula clauses; preserve remainder as unresolved scope."""
    # Natural-language explicit OR-list + AND clause, used across employment reviews.
    m=re.search(r'^(.+?) 사유를 OR 관계로 적용하고 (.+?)와 AND 관계로',reason)
    if m:
        terms=[t.strip() for t in m[1].split('·')]
        return dict(operator='AND',children=[dict(operator='OR',children=[dict(predicate_text=t) for t in terms]),dict(predicate_text=m[2])]),'EXPLICIT_LIST_AND'
    m=re.search(r'^(.+?)과 무관한 (.+?)를 제외 대상으로',reason)
    if m:
        return dict(operator='AND',children=[dict(operator='NOT',children=[dict(operator='OR',children=[dict(predicate_text=t) for t in m[1].split('·')])]),dict(predicate_text=m[2])]),'EXPLICIT_NOT_RELATED'
    prefix=re.split(r'(?:로|으로) 구조화',reason,maxsplit=1)[0]
    # A reviewer may explicitly introduce a track before a parenthesized formula.
    # Keep that prelude in the scope instruction; it is not a Boolean operand.
    prefix=re.sub(r'^.*?트랙에 한정하여\s*','',prefix)
    if '을 공통 자격' in prefix:prefix=prefix.split('을 공통 자격')[0]
    if re.search(r'\b(?:AND|OR|NOT)\b',prefix) and not re.search(r'\b(?:AND|OR)\s*(?:관계(?:로|를|\s*(?:유지|적용|연결))|구조로)',prefix):
        try:return parse_formula(prefix),'EXPLICIT_FORMULA_CLAUSE'
        except ValueError:pass
    return dict(predicate_text=reason),'DESCRIPTIVE_ONLY'

def scoped_duration(reason):
    m=re.search(r'(.+?) 내 영업\s*기간\s*(\d+)\s*(개월|년)\s*(이상|이하|미만|초과)',reason)
    if not m:return None
    location=m[1].split('아닌')[-1].strip()
    return dict(kind='SCOPED_OPERATION_DURATION',location_text=location,measured_quantity='OPERATION_IN_LOCATION',threshold=int(m[2]),unit='MONTH' if m[3]=='개월' else 'YEAR',comparison={'이상':'GTE','이하':'LTE','미만':'LT','초과':'GT'}[m[4]],reference_date=None,start_event=None,truth_value=None)

def leaves(tree):
    if 'predicate_text' in tree:return [tree['predicate_text']]
    return [p for c in tree['children'] for p in leaves(c)]

def truth(tree,facts):
    if 'predicate_text' in tree:return facts[tree['predicate_text']]
    if 'condition_ref' in tree:return facts[tree['condition_ref']]
    values=[truth(c,facts) for c in tree.get('children',[])];op=tree.get('operator')
    if op=='NOT':return {'SAT':'UNSAT','UNSAT':'SAT','UNKNOWN':'UNKNOWN'}[values[0]]
    if op=='AND':return 'UNSAT' if 'UNSAT' in values else 'SAT' if values and all(v=='SAT' for v in values) else 'UNKNOWN'
    if op=='OR':return 'SAT' if 'SAT' in values else 'UNSAT' if values and all(v=='UNSAT' for v in values) else 'UNKNOWN'
    return 'UNKNOWN'

def bind(tree,ids):
    if 'predicate_text' in tree:return {'condition_ref':ids[tree['predicate_text']]}
    return dict(operator=tree['operator'],children=[bind(c,ids) for c in tree['children']])

def equivalent_local(source,compiled,ids):
    terms=list(dict.fromkeys(leaves(source)))
    if len(terms)>7:return 'NOT_ENUMERATED_TOO_MANY_TERMS'
    for values in itertools.product(['SAT','UNSAT','UNKNOWN'],repeat=len(terms)):
        byterm=dict(zip(terms,values));byid={ids[t]:v for t,v in byterm.items()}
        if truth(source,byterm)!=truth(compiled,byid):return 'FAIL'
    return 'PASS_LOCAL_TRUTH_TABLE_ONLY'

def normalize_record(record):
    """Input is an immutable review envelope from the preceding candidate version."""
    r=copy.deepcopy(record);decision=r['human_decision'];reason=r['human_reason'];cid=r['original_atomic_condition_id']
    if decision!='수정':return r
    old=r['candidates'];narrative=any(any('NO_UNAMBIGUOUS' in u for u in c['unresolved']) for c in old)
    duration=scoped_duration(reason)
    old_split=len(old)>1 and all(c.get('split_predicate_text') for c in old)
    formula,mode=review_formula(reason)
    if old_split:
        formula=dict(operator=old[0]['split_relation'],children=[dict(predicate_text=c['split_predicate_text']) for c in old]);mode='PRESERVED_EXISTING_REVIEW_SPLIT'
    # Descriptive normalization is intentionally limited to unresolved reviews,
    # existing split predicates and measured-basis errors. Scalar good values stay.
    rewrite=narrative or old_split or duration is not None
    if not rewrite:
        r['normalization_v2']=dict(rule='PRESERVE_EXISTING_CANDIDATE',human_instruction=reason,global_logic_confirmed=False)
        return r
    terms=list(dict.fromkeys(leaves(formula)));new=[];ids={}
    for i,term in enumerate(terms):
        seed=old[i] if old_split else old[0];c=copy.deepcopy(seed)
        # IDs derive from parent ID and semantic content; no per-notice dispatch.
        newid=cid if len(terms)==1 else cid+'-S'+hashlib.sha256(term.encode()).hexdigest()[:10].upper()
        ids[term]=newid;g=c['gold_candidate'];a=c['structured_candidate']
        if g is None:
            c['unresolved'].append('NO_GOLD_EVIDENCE');new.append(c);continue
        a['atomic_condition_id']=newid
        semantic=duration if duration is not None else value_predicate(term,reason)
        # Existing Gold permits OBJECT value with nullable operator. This does
        # not assert that a qualitative requirement is satisfied or engine-ready.
        for target in [a,g]:
            target.update(field='QUALITATIVE_QUALIFICATION',operator=None,value=copy.deepcopy(semantic))
        a['attribute']='QUALITATIVE_QUALIFICATION';g['category']='QUALITATIVE_QUALIFICATION';g['value_type']='OBJECT'
        if duration:
            a['unit']=duration['unit'];g['unit']=duration['unit']
            a['applicability_scope']=reason;g['applicability_scope']=reason
        else:
            # Keep the source role and explicit track names, without copying the
            # entire compound predicate into every Gold leaf. Complete scope /
            # exception instructions remain in the sidecar, not an executed gate.
            tracks=list(dict.fromkeys(re.findall(r'[가-힣·]+\s*트랙',reason)))
            scope=seed['structured_candidate'].get('applicability_scope') or '적용 범위 미확정'
            if tracks:scope+='; 검수 의견 트랙: '+', '.join(tracks)
            a['applicability_scope']=scope;g['applicability_scope']=scope
        g.update(gold_condition_id=stable_gold_id(newid),review_status='UNREVIEWED',decision_possible=False,facts_sufficient=False,structure_capable=False)
        c.update(candidate_atomic_condition_id=newid,split_predicate_text=term,split_relation=formula.get('operator'),structured_candidate=a,gold_candidate=g,review_status='UNREVIEWED',candidate_status='DESCRIPTIVE_GOLD_CANDIDATE_NOT_ENGINE_READY')
        c['unresolved']=[u for u in c['unresolved'] if 'NO_UNAMBIGUOUS' not in u]+['TYPED_TRUTH_FACT_AND_GLOBAL_TRACK_LOGIC_UNCONFIRMED']
        if any(t in reason for t in ['미확정','확인 필요','기타','법령','붙임','관리기본계획']):c['unresolved'].append('OPEN_OR_EXTERNAL_CRITERIA_REMAIN_UNRESOLVED')
        c['semantic_review_notes']=dict(predicate_text=term,human_instruction=reason,kind=semantic['kind'],engine_execution_approved=False,old_candidate_id=seed['candidate_atomic_condition_id'],reference_basis_unknown=duration is not None)
        new.append(c)
    logic=bind(formula,ids)
    r.update(candidates=new,normalization_v2=dict(rule=mode,source_expression=formula,logic_candidate=logic,local_equivalence=equivalent_local(formula,logic,ids),human_instruction=reason,scope_remainder_status='UNRESOLVED; tracks/exceptions/external criteria preserved in instruction, not executed',global_logic_confirmed=False))
    return r

def csvout(path,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def protected_paths():
    # Reconstruct the exact 71-file set used by follow-up diagnosis.
    paths={p for p in SOURCE.iterdir() if p.is_file()}
    dirs=['data/eval/new_three_value_review_v2_20261207','data/eval/new_three_value_review_v3_20261207','schemas/conditions','data/goldsets/conditions/v1.1/20261126/final30/development']
    paths.update(p for d in dirs for p in (ROOT/d).iterdir() if p.is_file())
    paths.add(ROOT/'outputs/new_condition_extraction_human_review_completed.xlsx');paths.add(ROOT/'data/eval/gold30_extraction_baseline_20261128.json')
    manifest=json.loads((SOURCE/'candidate_manifest.json').read_text(encoding='utf-8'))
    paths.update(ROOT/p for p in manifest['source_hashes'])
    paths.add(SOURCE/'.build/normalize.py')
    paths.update(ROOT/'tools'/n for n in ['evaluate_condition_pipeline.py','evaluate_condition_pipeline_v11.py','evaluate_new_condition_extraction.py','extract_condition_candidates.py','new_evalset_schema_adapter.py'])
    return sorted(paths)

def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    protected={p:sha(p) for p in protected_paths()};assert len(protected)==71
    original=read(SOURCE/'normalization_review_candidates.jsonl');normalized=[normalize_record(r) for r in original]
    vv=validators();sections={s['청크 ID']:s['수집된 원문 그대로'] for s in read(ROOT/'data/eval/new_three_value_review_v2_20261207/input_sections.jsonl')}
    maps=[];diffs=[];align=[];unresolved=[];golds=[]
    for old,r in zip(original,normalized):
        assert old['human_reason']==r['human_reason'] and old['human_decision']==r['human_decision']
        if r['human_decision']!='수정':assert old==r
        for c in r['candidates']:
            aid=c['candidate_atomic_condition_id'];g=c['gold_candidate'];maps.append(dict(original_atomic_condition_id=r['original_atomic_condition_id'],source_condition_id=r['source_condition_id'],candidate_atomic_condition_id=aid,candidate_gold_id=g['gold_condition_id'] if g else None,notice_id=r['notice_id'],human_decision=r['human_decision'],notice_hold=r['notice_hold'],review_status='UNREVIEWED'))
            if g:
                errors=list(vv['gold'].iter_errors(g));assert not errors,(aid,[e.message for e in errors]);golds.append(g)
                for e in g['evidence_references']:
                    assert e['document_id'].split('#')[0]==r['notice_id']
                    assert sections[e['document_id']][e['start_char']:e['end_char']]==e['evidence_text']
            if c['unresolved'] or not g:unresolved.append(dict(original_atomic_condition_id=r['original_atomic_condition_id'],candidate_atomic_condition_id=aid,reasons=json.dumps(c['unresolved'],ensure_ascii=False),gold_missing=g is None,global_semantics_confirmed=False,notice_hold=r['notice_hold'],review_status='UNREVIEWED'))
        old_g=[c['gold_candidate'] for c in old['candidates']];new_g=[c['gold_candidate'] for c in r['candidates']]
        diffs.append(dict(original_atomic_condition_id=r['original_atomic_condition_id'],human_decision=r['human_decision'],old_candidate_ids='|'.join(c['candidate_atomic_condition_id'] for c in old['candidates']),new_candidate_ids='|'.join(c['candidate_atomic_condition_id'] for c in r['candidates']),changed=old_g!=new_g,old_gold=json.dumps(old_g,ensure_ascii=False),new_gold=json.dumps(new_g,ensure_ascii=False),human_reason=r['human_reason'],review_status='UNREVIEWED'))
        fingerprints=[json.dumps({k:g.get(k) for k in ['condition_type','field','operator','value','value_type','unit','applicability_scope','raw_text']},ensure_ascii=False,sort_keys=True) for g in new_g if g]
        align.append(dict(original_atomic_condition_id=r['original_atomic_condition_id'],human_decision=r['human_decision'],source_id_and_reason_preserved=True,candidate_count=len(new_g),gold_schema_pass=all(g is not None for g in new_g),distinct_gold_semantics=len(fingerprints)==len(set(fingerprints)),local_logic_check=r.get('normalization_v2',{}).get('local_equivalence','NOT_REWRITTEN'),global_logic_confirmed=False,scope_and_exception_instruction_preserved=r['human_reason'],reference_status='Original unknowns retained; no dates inferred',notice_hold=r['notice_hold'],review_status='UNREVIEWED'))
    ids=[r['candidate_atomic_condition_id'] for r in maps];assert len(set(ids))==len(ids)
    assert len(normalized)==103
    def dump(name,rows):(out/name).write_text(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True)+'\n' for r in rows),encoding='utf-8')
    dump('normalization_review_candidates_v2.jsonl',normalized);dump('gold_condition_candidates_v2.jsonl',golds)
    csvout(out/'candidate_id_mapping_v2.csv',maps);csvout(out/'normalization_before_after.csv',diffs);csvout(out/'semantic_alignment_validation.csv',align);csvout(out/'unresolved_conditions.csv',unresolved)
    assert all(sha(p)==h for p,h in protected.items())
    summary=dict(original_conditions=len(normalized),new_atomic_candidates=len(ids),gold_nodes_valid=len(golds),missing_gold=len(ids)-len(golds),approved_unchanged=sum(r['human_decision']=='승인' for r in normalized),modified_sources=sum(r['human_decision']=='수정' for r in normalized),held_sources=sum(r['human_decision']=='보류' for r in normalized),protected_hashes_unchanged=len(protected),official_approval=False,scores_computed=False)
    (out/'normalization_improvement_report.md').write_text('# 정규화 의미 보완 후보 v2\n\n'+json.dumps(summary,ensure_ascii=False,indent=2)+'\n\n새 정규화 규칙은 공고/조건 ID로 분기하지 않고 사람 의견의 명시적 논리문법, 기존 분할 predicate 및 측정 basis를 처리한다. 기존 버전은 수정하지 않았다.\n\n13건의 미적용 의견은 기존 Gold OBJECT 값에 독립 predicate/명시 논리문법으로 보존했다. 명시식이 없거나 외부기준이 부족한 경우 서술형 단일 predicate 및 미확정 scope로 남긴다. 8개 분할군은 개별 predicate_text를 Gold value에 담아 서로 구분한다. 없는 true/false 사실값을 만들지 않았다.\n\n일반 업력과 지역 영업기간을 구분: 지역 영업기간은 QUALITATIVE_QUALIFICATION + OBJECT(kind=SCOPED_OPERATION_DURATION, threshold/unit/comparison/location)을 사용한다. operator는 null이며 BUSINESS_AGE 실행 경로로 전달할 수 없다. 시작사건과 기준일은 null이다. 기존 Gold 스키마 내 자료형이지만 엔진의 새 실행 predicate를 구현한 것은 아니다.\n\nAND/OR/NOT의 국소 수식과 생성 leaf 참조는 합성3값 진리표로 보존 여부를 검사한다. 이는 실제 공고 전체 신청자격 동치/성능 평가가 아니다. 트랙·예외·열린목록·기관·외부자료 기준은 human_instruction/scope에 보존하고 global_logic_confirmed=false로 유지한다. 서술형 Gold shape 통과를 독립 의미 검수 완료나 실행가능한 Gold로 승격하지 않는다.\n\n스키마 확장: 이번 저장 표현에는 확장하지 않았다. 이후 실행을 원한다면 OBJECT predicate 종류별 fact binding/인증·측정 basis 및 미확정 전파 계약이 별도 필요하다. 기존 스키마가 OBJECT를 허용한다는 사실만으로 기존 엔진이 이를 지원한다고 주장하지 않는다.\n\n승인38건/보류10건은 후보와 Gold까지 그대로 유지한다. N17-C05는 근거 부족으로 Gold null을 유지하며 N02/N08 HOLD는 기존 envelope에서 그대로 계승한다. 모든 신규후보 UNREVIEWED. 보호71개 hash 일치. 공식 성능 재평가 없음.\n',encoding='utf-8')
    with (SOURCE/'followup_diagnosis/normalization_blocker_analysis.csv').open(encoding='utf-8-sig') as f:target13={r['original_atomic_condition_id'] for r in csv.DictReader(f)}
    with (SOURCE/'followup_diagnosis/human_review_alignment_report.csv').open(encoding='utf-8-sig') as f:target8={r['original_atomic_condition_id'] for r in csv.DictReader(f) if r['split_predicates_distinguishable_in_gold']=='False'}
    assert len(target13)==13 and len(target8)==8
    alignment={r['original_atomic_condition_id']:r for r in align}
    assert all(alignment[cid]['distinct_gold_semantics'] for cid in target8)
    assert all(alignment[cid]['local_logic_check']=='PASS_LOCAL_TRUTH_TABLE_ONLY' for cid in target8)
    with (out/'normalization_improvement_report.md').open('a',encoding='utf-8') as f:
        f.write('\n## 13건 처리 결과와 잔여 검수\n\n|원본 원자 ID|의미 유형 규칙|후보 수|잔여 상태|\n|---|---|---:|---|\n')
        for r in normalized:
            if r['original_atomic_condition_id'] in target13:
                f.write('|'+r['original_atomic_condition_id']+'|'+r['normalization_v2']['rule']+'|'+str(len(r['candidates']))+'|정성 사실·외부 기준·공고 전체 트랙/예외 미확정 유지|\n')
        f.write('\n8개 기존 분할군 모두 Gold 핵심값이 서로 구별되며 국소 AND/OR 합성 진리표를 통과했다. N03 영업기간의 OBJECT 값은 지역·3개월·GTE를 보존하고 일반 업력으로 실행하지 않는다. 불명확한 논리/법령/참고자료와 전체 트랙 동치는 확정하지 않았다.\n')
    (out/'protected_hashes_and_validation.json').write_text(json.dumps(dict(summary=summary,normalizer_sha256=sha(Path(__file__)),protected={str(p.relative_to(ROOT)):h for p,h in protected.items()},output_hashes={p.name:sha(p) for p in out.iterdir() if p.is_file() and p.name!='protected_hashes_and_validation.json'}),ensure_ascii=False,indent=2),encoding='utf-8')
    return summary

if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False))
