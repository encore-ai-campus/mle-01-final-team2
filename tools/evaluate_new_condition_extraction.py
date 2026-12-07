"""Guarded condition-only evaluation. Reuses existing strict matching unchanged."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
import os
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import evaluate_condition_pipeline as legacy
from tools.new_evalset_schema_adapter import validators

VERSION='new-condition-only-1.0'
POLICY='evaluate_condition_pipeline.semantic_signature+evidence_exact+maximum_matching'
ROLES={'sections','chunks','atoms','mapping','gold','predictions','notices','prior_ids'}

def read(path):return legacy.read_jsonl(path)
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def preflight(manifest_path):
    manifest_path=Path(manifest_path);m=json.loads(manifest_path.read_text(encoding='utf-8'))
    errors=[];rows={};paths={}
    def block(code,record=None,detail=None):errors.append(dict(code=code,record=record,detail=detail))
    if m.get('runner_version')!=VERSION or m.get('matching_policy')!=POLICY:block('POLICY_VERSION_MISMATCH')
    if m.get('matcher_sha256')!=sha(Path(legacy.__file__)):block('MATCHER_HASH_MISMATCH')
    if m.get('evaluation_scope') not in {'PROVIDED_MATERIALS','WHOLE_NOTICE'}:block('SCOPE_UNDECLARED')
    if m.get('kind') not in {'SYNTHETIC_TEST','NEW_REVIEWED_EVALUATION'}:block('DATASET_KIND_UNDECLARED')
    for name,expected in m.get('provenance_hashes',{}).items():
        p=ROOT/name
        if not p.is_file() or sha(p)!=expected:block('PROVENANCE_HASH_MISMATCH',name)
    if m.get('extractor_sha256') and sha(ROOT/'tools/extract_condition_candidates.py')!=m['extractor_sha256']:block('EXTRACTOR_VERSION_MISMATCH')
    for role in sorted(ROLES):
        spec=m.get('files',{}).get(role)
        if not spec:block('MISSING_INPUT',role);continue
        path=(manifest_path.parent/spec['path']).resolve();paths[role]=path
        if not path.is_file() or sha(path)!=spec.get('sha256'):block('INPUT_HASH_MISMATCH',role);continue
        try:rows[role]=read(path)
        except (ValueError,TypeError) as e:block('INVALID_JSONL',role,str(e));continue
        if len(rows[role])!=spec.get('records'):block('RECORD_COUNT_MISMATCH',role)
    if set(rows)!=ROLES:return dict(status='BLOCKED',errors=errors,scores_computed=False,notices=[],runner_version=VERSION)
    def index(role,key):
        values={}
        for r in rows[role]:
            rid=r.get(key)
            if not rid or rid in values:block('DUPLICATE_OR_MISSING_ID',role,str(rid))
            values[rid]=r
        return values
    notices=index('notices','notice_id');atoms=index('atoms','atomic_condition_id');mapping=index('mapping','atomic_condition_id');gold=index('gold','gold_condition_id');preds=index('predictions','notice_id');sections=index('sections','청크 ID');chunks=index('chunks','chunk_id')
    if not notices:block('EMPTY_NOTICE_SET')
    if set(atoms)!=set(mapping):block('ATOM_MAPPING_COVERAGE')
    if len({r.get('gold_condition_id') for r in mapping.values()})!=len(mapping):block('GOLD_MAPPING_NOT_ONE_TO_ONE')
    # A mapping without a Gold node remains a blocker, never silently excluded.
    if {r.get('gold_condition_id') for r in mapping.values()}!=set(gold):block('GOLD_MAPPING_COVERAGE')
    source_ids={a.get('source_condition_id') for a in atoms.values()}
    if None in source_ids:block('MISSING_SOURCE_CONDITION_ID')
    if set(preds)!=set(notices):block('PREDICTION_NOTICE_COVERAGE')
    for sid,s in sections.items():
        ch=chunks.get(sid)
        if not ch or ch.get('text')!=s.get('수집된 원문 그대로'):block('CHUNK_TEXT_MISMATCH',sid)
        if ch and ch.get('notice_id') not in notices:block('ORPHAN_SOURCE_NOTICE',sid)
    if set(sections)!=set(chunks):block('SOURCE_CHUNK_COVERAGE')
    prior={r['notice_id'] for r in rows['prior_ids']}
    vv=validators();prediction_schemas=legacy.schema_validators();gold_by_notice={nid:[] for nid in notices}
    for aid,a in atoms.items():
        mp=mapping.get(aid,{})
        if a.get('notice_id') not in notices:block('ORPHAN_ATOM',aid)
        if mp.get('notice_id')!=a.get('notice_id') or mp.get('source_condition_id')!=a.get('source_condition_id'):block('MAPPING_IDENTITY_MISMATCH',aid)
        g=gold.get(mp.get('gold_condition_id'))
        if not g:continue
        gold_by_notice.get(a.get('notice_id'),[]).append(g)
        for e in vv['gold'].iter_errors(g):block('GOLD_SCHEMA_INVALID',aid,e.message)
        if g.get('review_status')!='VERIFIED':block('UNREVIEWED_GOLD',aid)
        if g.get('operator') is None or g.get('value_type')=='UNKNOWN' or not g.get('structure_capable'):block('UNRESOLVED_GOLD_SEMANTICS',aid)
        for ev in g.get('evidence_references',[]):
            sid=ev.get('document_id');text=sections.get(sid,{}).get('수집된 원문 그대로')
            ch=chunks.get(sid,{})
            if ch.get('notice_id')!=a.get('notice_id'):block('EVIDENCE_NOTICE_MISMATCH',aid)
            if text is None or not _roundtrip(text,ev.get('start_char'),ev.get('end_char'),ev.get('evidence_text')):block('GOLD_EVIDENCE_MISMATCH',aid)
        primary=g.get('evidence_references',[{}])[0] if g.get('evidence_references') else {}
        ref=g.get('evidence_reference') or {}
        if not primary or (g.get('raw_text'),ref.get('start_char'),ref.get('end_char'))!=(primary.get('evidence_text'),primary.get('start_char'),primary.get('end_char')):block('PRIMARY_EVIDENCE_MISMATCH',aid)
        # Legacy evidence matching has no document_id comparison. Require a
        # document-qualified source_field to prevent cross-section false matches.
        if g.get('source_field')!=str(primary.get('document_id'))+':text':block('UNSCOPED_GOLD_SOURCE_FIELD',aid)
    prediction_ids=set()
    for nid,r in preds.items():
        for c in r.get('conditions',[]):
            cid=c.get('condition_id')
            if cid in prediction_ids:block('DUPLICATE_PREDICTION_ID',cid)
            prediction_ids.add(cid)
            version=c.get('schema_version')
            if version not in {'1.0','1.1'}:block('PREDICTION_VERSION_UNSUPPORTED',cid);continue
            validator=prediction_schemas['condition-v1.schema.json'] if version=='1.0' else vv['condition']
            for e in validator.iter_errors(c):block('PREDICTION_SCHEMA_INVALID',cid,e.message)
            if c.get('notice_id')!=nid:block('PREDICTION_NOTICE_MISMATCH',cid)
            src=c.get('source') or {};loc=src.get('location') or {};sids=src.get('chunk_ids') or []
            if len(sids)!=1 or src.get('source_field')!=sids[0]+':text':block('UNSCOPED_PREDICTION_SOURCE',cid);continue
            sid=sids[0];text=sections.get(sid,{}).get('수집된 원문 그대로')
            if chunks.get(sid,{}).get('notice_id')!=nid or text is None or not _roundtrip(text,loc.get('start_char'),loc.get('end_char'),src.get('evidence_text')):block('PREDICTION_EVIDENCE_MISMATCH',cid)
    availability=[]
    for nid,n in notices.items():
        reasons=[]
        own_ids={aid for aid,a in atoms.items() if a.get('notice_id')==nid}
        own_ids|={c.get('condition_id') for c in preds.get(nid,{}).get('conditions',[])}
        inherited={e['code'] for e in errors if e.get('record') in own_ids or e.get('record') is None}
        if nid in prior:reasons.append('PRIOR_DATA_OVERLAP')
        if n.get('hold'):reasons.append('NOTICE_HOLD')
        if n.get('review_status')!='VERIFIED' or n.get('adjudication_status') not in legacy.REVIEWED_COMPLETE:reasons.append('UNREVIEWED_NOTICE')
        if not n.get('provided_scope_complete'):reasons.append('PROVIDED_SCOPE_INCOMPLETE')
        if m.get('evaluation_scope')=='WHOLE_NOTICE' and not n.get('whole_notice_complete'):reasons.append('WHOLE_NOTICE_INCOMPLETE')
        if not n.get('independent_human_review'):reasons.append('INDEPENDENT_REVIEW_MISSING')
        if not n.get('source_condition_coverage_reviewed'):reasons.append('SOURCE_CONDITION_COVERAGE_UNREVIEWED')
        if n.get('semantic_overlap_status')!='CLEARED':reasons.append('PROJECT_OVERLAP_UNRESOLVED')
        for reason in reasons:block(reason,nid)
        all_reasons=sorted(inherited|set(reasons))
        availability.append(dict(notice_id=nid,scope=m['evaluation_scope'],status='HOLD' if n.get('hold') else 'BLOCKED' if all_reasons else 'PREFLIGHT_NOTICE_CHECKS_PASS',reasons=all_reasons,officially_approved=False))
    # Check source stability across the full inspection.
    for role,path in paths.items():
        if sha(path)!=m['files'][role]['sha256']:block('INPUT_CHANGED_DURING_PREFLIGHT',role)
    return dict(status='PASS' if not errors else 'BLOCKED',errors=errors,scores_computed=False,notices=availability,runner_version=VERSION,matching_policy=POLICY,scope=m['evaluation_scope'])

def _roundtrip(text,start,end,quote):return isinstance(start,int) and isinstance(end,int) and 0<=start<end<=len(text) and text[start:end]==quote

def execute(manifest_path):
    check=preflight(manifest_path)
    if check['status']!='PASS':return check
    path=Path(manifest_path);m=json.loads(path.read_text(encoding='utf-8'))
    rows={k:read(path.parent/v['path']) for k,v in m['files'].items()}
    # Recheck hashes after reloading, before matching.
    if any(sha(path.parent/v['path'])!=v['sha256'] for v in m['files'].values()):raise ValueError('INPUT_CHANGED_BEFORE_SCORING')
    gm={g['gold_condition_id']:g for g in rows['gold']};groups={n['notice_id']:[] for n in rows['notices']}
    for mp in rows['mapping']:groups[mp['notice_id']].append(gm[mp['gold_condition_id']])
    records=[dict(notice_id=nid,source_system=nid.split(':')[0],gold_conditions=g) for nid,g in sorted(groups.items())]
    metrics=legacy.evaluate_conditions(records,{p['notice_id']:p['conditions'] for p in rows['predictions']})
    return dict(status='EVALUATED',kind=m['kind'],scope=m['evaluation_scope'],runner_version=VERSION,matching_policy=POLICY,scores_computed=True,metrics=metrics)

def prepare(out):
    """Prepare today's unreviewed inputs and existing A predictions; never score."""
    from tools.extract_condition_candidates import extract_one
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    v2=ROOT/'data/eval/new_three_value_review_v2_20261207'
    v3=ROOT/'data/eval/new_three_value_review_v3_20261207'
    adapted=ROOT/'data/eval/new_three_value_adapter_comparison_20261207'
    dependencies=[v2/'input_sections.jsonl',v2/'input_chunks.jsonl',v2/'new_evalset_snapshot_manifest.json',v3/'new_evalset_atomic_conditions_draft.jsonl',adapted/'id_mapping.jsonl',adapted/'gold_conditions.jsonl']
    frozen={p:sha(p) for p in dependencies}
    source_manifest=json.loads((v2/'new_evalset_snapshot_manifest.json').read_text(encoding='utf-8'))
    for name in ['input_sections.jsonl','input_chunks.jsonl']:
        if sha(v2/name)!=source_manifest['files'][name]['sha256']:raise ValueError('FIXED_SOURCE_HASH_MISMATCH')
    sections=read(v2/'input_sections.jsonl');chunks=read(v2/'input_chunks.jsonl');chunkmap={c['chunk_id']:c for c in chunks}
    notices={c['notice_id'] for c in chunks};groups={n:[] for n in notices};raw_predictions=[]
    for s in sections:
        sid=s['청크 ID'];ch=chunkmap[sid];nid=ch['notice_id']
        row=dict(notice_id=nid,source_system=nid.split(':')[0],raw_text=s['수집된 원문 그대로'],chunk_ids=[sid],evidence=[dict(source_kind='CHUNK',chunk_ids=[sid])])
        for original in extract_one(row):
            # Same extraction values/spans; qualify identifiers and coordinate
            # namespace in the transport copy. Keep untouched output alongside.
            c=json.loads(json.dumps(original));c['condition_id']=original['condition_id']+':'+hashlib.sha256(sid.encode()).hexdigest()[:12]
            c['source']['source_field']=sid+':text';c['source']['chunk_ids']=[sid];c['source']['source_kind']='CHUNK'
            groups[nid].append(c);raw_predictions.append(dict(source_document_id=sid,original_condition=original,transport_condition_id=c['condition_id']))
    atomrows=read(v3/'new_evalset_atomic_conditions_draft.jsonl');caseids={a['notice_id']:a['source_condition_id'][:3] for a in atomrows}
    scope=[dict(notice_id=n,case_id=caseids[n],review_status='UNREVIEWED',adjudication_status='UNREVIEWED',provided_scope_complete=False,whole_notice_complete=False,independent_human_review=False,source_condition_coverage_reviewed=False,semantic_overlap_status='HOLD' if caseids[n] in {'N02','N08'} else 'UNREVIEWED',hold=caseids[n] in {'N02','N08'},hold_reason='N02/N08 existing HOLD' if caseids[n] in {'N02','N08'} else 'independent review pending') for n in sorted(notices)]
    previous=read(ROOT/'data/eval/condition_review_30_20261207/context_extraction_predictions.jsonl')
    oldgold=read(ROOT/'data/goldsets/conditions/v1.1/20261126/final30/development/reviewed_condition_gold.jsonl')
    prior=[dict(notice_id=n) for n in sorted({r['notice_id'] for r in previous+oldgold})]
    for name,rows in [('notice_scope.jsonl',scope),('prior_ids.jsonl',prior),('predictions_A.jsonl',[dict(notice_id=n,conditions=groups[n]) for n in sorted(groups)]),('predictions_A_original.jsonl',raw_predictions)]:
        legacy.write_jsonl(out/name,rows)
    roles=dict(sections=v2/'input_sections.jsonl',chunks=v2/'input_chunks.jsonl',atoms=v3/'new_evalset_atomic_conditions_draft.jsonl',mapping=adapted/'id_mapping.jsonl',gold=adapted/'gold_conditions.jsonl',predictions=out/'predictions_A.jsonl',notices=out/'notice_scope.jsonl',prior_ids=out/'prior_ids.jsonl')
    m=dict(kind='NEW_REVIEWED_EVALUATION',runner_version=VERSION,matching_policy=POLICY,matcher_sha256=sha(Path(legacy.__file__)),evaluation_scope='PROVIDED_MATERIALS',files={k:dict(path=os.path.relpath(p,out),sha256=sha(p),records=len(read(p))) for k,p in roles.items()},provenance_hashes={str(p.relative_to(ROOT)):h for p,h in frozen.items()},extractor_sha256=sha(ROOT/'tools/extract_condition_candidates.py'),original_predictions_sha256=sha(out/'predictions_A_original.jsonl'),note='All source review states unchanged; transport namespaces only; not official scores')
    manifest=out/'input_manifest.json';manifest.write_text(json.dumps(m,ensure_ascii=False,indent=2,sort_keys=True),encoding='utf-8')
    result=preflight(manifest)
    (out/'preflight.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True),encoding='utf-8')
    (out/'notice_availability.jsonl').write_text(''.join(json.dumps(n,ensure_ascii=False)+'\n' for n in result['notices']),encoding='utf-8')
    assert all(sha(p)==h for p,h in frozen.items())
    return result

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--manifest',type=Path);ap.add_argument('--out',required=True,type=Path);ap.add_argument('--execute',action='store_true');ap.add_argument('--prepare-unreviewed',action='store_true');a=ap.parse_args()
    if a.prepare_unreviewed:
        if a.execute or a.manifest:ap.error('Preparation cannot execute or replace a manifest')
        return 2 if prepare(a.out)['status']=='BLOCKED' else 0
    if not a.manifest:ap.error('--manifest required')
    result=execute(a.manifest) if a.execute else preflight(a.manifest)
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True),encoding='utf-8')
    return 2 if result['status']=='BLOCKED' else 0
if __name__=='__main__':raise SystemExit(main())
