"""Compare DB-profile service predictions with user-confirmed, source-limited labels.

Agreement is diagnostic, not independent full-notice eligibility accuracy.
No rule changes, DB writes, label ingestion, or external model calls.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import evaluation_profiles as db_profiles  # noqa: E402

VERDICTS=('ELIGIBLE','NOT_ELIGIBLE','NEEDS_CHECK')
DEFAULT_PACKET=ROOT/'data/reviews/three_value_holdout/20261204_v2'


def index_rows(rows,key):
    out={}
    for row in rows:
        value=row[key]
        if value in out:
            raise ValueError(f'Duplicate {key}: {value}')
        out[value]=row
    return out


def compare(labels, predictions):
    reference=index_rows(labels,'judgment_id')
    predicted=index_rows(predictions,'judgment_id')
    if not reference or set(reference)!=set(predicted):
        raise ValueError('Reference/prediction coverage is empty or differs; cannot report full agreement')
    confusion={a:{b:0 for b in VERDICTS} for a in VERDICTS}
    cases=[]
    for jid,ref in reference.items():
        row=predicted[jid]
        if (ref.get('case_id')!=row.get('case_id') or ref.get('profile_id')!=row.get('profile_id')
                or ref.get('notice_id')!=row['result'].get('notice_id')):
            raise ValueError(f'Notice/profile pairing differs: {jid}')
        want,got=ref['overall'],row['result']['verdict']
        if want not in VERDICTS or got not in VERDICTS:
            raise ValueError('Unsupported verdict')
        if ref.get('review_status') not in {'동의','수정'}:
            raise ValueError(f'Reference is not confirmed: {jid}')
        if any(r.get('source')=='gold' for r in row['result'].get('requirements',[])):
            raise ValueError('A tested notice has attached gold requirements; audit label leakage first')
        confusion[want][got]+=1
        result=row['result']
        cases.append({'judgment_id':jid,'case_id':ref['case_id'],'notice_id':ref['notice_id'],
                      'profile_id':ref['profile_id'],'reference':want,'service':got,'agree':want==got,
                      'reference_reason':ref['reason'],'service_reasons':result.get('reasons',[]),
                      'evaluated_conditions':len(result.get('conditions',[])),
                      'condition_explanations':[c['reason'] for c in result.get('conditions',[])],
                      'label_scope':ref.get('label_scope')})
    n=len(cases)
    agreement=sum(r['agree'] for r in cases)
    held_decided=[r for r in cases if r['reference']!='NEEDS_CHECK' and r['service']=='NEEDS_CHECK']
    mismatches=[r for r in cases if not r['agree']]
    return {'judgments':n,'notices':len({r['notice_id'] for r in cases}),
            'agree':agreement,'disagree':n-agreement,'agreement_rate':agreement/n,
            'reference_counts':dict(Counter(r['reference'] for r in cases)),
            'service_counts':dict(Counter(r['service'] for r in cases)),
            'confusion_reference_to_service':confusion,
            'service_needs_check_rate':sum(r['service']=='NEEDS_CHECK' for r in cases)/n,
            'service_decision_coverage':sum(r['service']!='NEEDS_CHECK' for r in cases)/n,
            'incorrect_eligible_relative_to_reference':sum(r['service']=='ELIGIBLE' and r['reference']!='ELIGIBLE' for r in cases),
            'incorrect_ineligible_relative_to_reference':sum(r['service']=='NOT_ELIGIBLE' and r['reference']!='NOT_ELIGIBLE' for r in cases),
            'reference_decided':sum(r['reference']!='NEEDS_CHECK' for r in cases),
            'held_reference_decided':len(held_decided),
            'held_reference_eligible':sum(r['reference']=='ELIGIBLE' for r in held_decided),
            'held_reference_ineligible':sum(r['reference']=='NOT_ELIGIBLE' for r in held_decided),
            'zero_condition_pairs':sum(r['evaluated_conditions']==0 for r in cases),
            'mismatch_zero_condition_pairs':sum(r['evaluated_conditions']==0 for r in mismatches),
            'mismatch_reason_counts_nonexclusive':dict(Counter(reason for r in mismatches for reason in set(r['service_reasons']))),
            'cases':cases}


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_provenance(labels, packet):
    """Reject absent approval records and labels paired with different assignments."""
    approval = labels.get('user_approval') or {}
    digest = labels.get('workbook_sha256')
    if (not isinstance(digest, str) or len(digest) != 64
            or any(c not in '0123456789abcdef' for c in digest)
            or approval.get('workbook_sha256') != digest
            or approval.get('dataset_id') != packet['dataset_id']
            or approval.get('mode') != 'USER_INSTRUCTED_BATCH_CONFIRMATION'
            or approval.get('source_scope') != 'PROVIDED_MATERIALS_ONLY'
            or not str(approval.get('user_instruction') or '').strip()):
        raise ValueError('User confirmation provenance is missing or differs')
    expected = {f"{n['case_id']}-{pid}": (n['case_id'], n['notice_id'], pid)
                for n in packet['notices'] for pid in n['profile_ids']}
    rows = index_rows(labels['judgments'], 'judgment_id')
    if not expected or set(rows) != set(expected):
        raise ValueError('Confirmed labels do not cover the frozen assignments')
    for jid, identity in expected.items():
        row = rows[jid]
        if (row.get('case_id'), row.get('notice_id'), row.get('profile_id')) != identity:
            raise ValueError(f'Confirmed label pairing differs from frozen assignments: {jid}')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--packet-dir',type=Path,default=DEFAULT_PACKET)
    ap.add_argument('--out-dir',type=Path)
    args=ap.parse_args()
    folder=args.packet_dir.resolve()
    out=args.out_dir or folder/'evaluation_baseline_20261204'
    label_file=folder/'reviewed/user_confirmed_review.json'
    packet=json.loads((folder/'packet.json').read_text(encoding='utf-8'))
    labels=json.loads(label_file.read_text(encoding='utf-8'))
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    if file_hash(folder/'packet.json')!=manifest['packet_sha256'] or labels['source_packet_sha256']!=manifest['packet_sha256']:
        raise ValueError('Frozen source packet hash differs')
    if labels['dataset_id']!=packet['dataset_id'] or labels['as_of']!=packet['as_of']:
        raise ValueError('Reference date/dataset differs')
    validate_provenance(labels, packet)
    sources=[label_file,folder/'packet.json',ROOT/'tools/graphrag/evaluator.py',ROOT/'tools/graphrag/gold_bridge.py',
             ROOT/'tools/graphrag/engine.py',Path(__file__).resolve()]
    hashes={str(p.relative_to(ROOT)):file_hash(p) for p in sources}
    from dotenv import dotenv_values
    rest=db_profiles.SupabaseRest.from_env(dotenv_values(ROOT/'.env'))
    if rest is None:
        raise ValueError('Supabase is not configured')
    # Read-only wrapper exposes no seed/insert operation in this run.
    predictions=db_profiles.evaluate(db_profiles.ExistingEvalRunsProfiles(rest),packet)
    result=compare(labels['judgments'],predictions['predictions'])
    from tools.graphrag.engine import Engine
    eng=Engine(as_of=date.fromisoformat(packet['as_of']))
    tested=[eng.by_id[n['notice_id']] for n in packet['notices']]
    result.update({'dataset_id':packet['dataset_id'],'as_of':packet['as_of'],
                   'measurement':'AGREEMENT_WITH_USER_CONFIRMED_PROVIDED_MATERIAL_LABELS',
                   'independent_blind_gold':False,'whole_notice_accuracy_claim':False,
                   'profile_source':predictions['profile_source'],'profile_rows_verified':predictions['profile_rows_verified'],
                   'source_scope':labels.get('source_scope'),'branch':subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip(),
                   'head':subprocess.check_output(['git','rev-parse','--short','HEAD'],cwd=ROOT,text=True).strip(),
                   'text_requirements':dict(Counter(n.get('text_requirements','unparsed') for n in tested)),
                   'attached_gold_notice_count':sum(bool(n.get('gold_requirements')) for n in tested),
                   'review_only_fact_keys_not_consumed_as_Profile_fields':sorted({k for p in packet['profiles'] for k in p.get('review_only_facts',{})}),
                   'source_sha256':hashes,'source_unchanged':all(file_hash(p)==hashes[str(p.relative_to(ROOT))] for p in sources),
                   'db_writes':0,'rule_changes':False,'labels_attached_to_engine':False})
    if not result['source_unchanged']:
        raise ValueError('Source or reference changed during evaluation')
    out.mkdir(parents=True,exist_ok=True)
    (out/'predictions.json').write_text(json.dumps(predictions,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (out/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    for name,rows in [('all_cases',result['cases']),('mismatches',[r for r in result['cases'] if not r['agree']])]:
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(result['cases'][0]));writer.writeheader()
            writer.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in r.items()} for r in rows)
    small={k:v for k,v in result.items() if k not in {'cases','source_sha256'}}
    print(json.dumps(small,ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
