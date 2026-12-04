"""Seed synthetic DB profiles and use fetched rows to evaluate the frozen 60 cases.

Default storage is input-fixture metadata in existing eval_runs; no DDL is needed.
No real user tables are accessed.
Existing rows are never overwritten; credentials and URLs are not printed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
from api.repositories.supabase_rest import SupabaseError, SupabaseRest  # noqa: E402

PACKET_DIR = ROOT / 'data/reviews/three_value_holdout/20261203'
TABLE = 'evaluation_profiles'
FIELDS = 'dataset_id,profile_id,label,profile,review_only_facts,as_of,is_temporary,expires_at'


class ExistingEvalRunsProfiles:
    """Store input fixtures in the existing eval_runs JSON metadata, never user rows.

    Fixture rows have no verdict and a distinct variant/outcome, so they are not
    presented as measured evaluation results. No shared row is overwritten.
    """
    storage_table = 'eval_runs'
    variant = 'evaluation_profile_fixture_v1'

    def __init__(self, rest):
        self.rest = rest

    @staticmethod
    def run_label(dataset):
        return dataset + '::temporary-profile-inputs-v1'

    @staticmethod
    def row_id(dataset, pid):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, 'mle-team2/eval-profile/' + dataset + '/' + pid))

    def select(self, table, columns, filters):
        if table != TABLE or set(filters) != {'dataset_id'} or not filters['dataset_id'].startswith('eq.'):
            raise ValueError('Evaluation profile storage requires one exact dataset filter')
        dataset = filters['dataset_id'][3:]
        records = self.rest.select(self.storage_table, 'id,run_label,dataset,system_variant,case_id,verdict,outcome,metrics',
                                   {'run_label': 'eq.' + self.run_label(dataset), 'dataset': 'eq.' + dataset,
                                    'system_variant': 'eq.' + self.variant})
        rows = []
        for r in records:
            meta = r.get('metrics') or {}
            row = meta.get('evaluation_profile_input')
            if (not isinstance(row, dict) or r.get('id') != self.row_id(dataset, row.get('profile_id', ''))
                    or r.get('case_id') != row.get('profile_id') or r.get('verdict') is not None
                    or r.get('outcome') != 'TEMPORARY_PROFILE_INPUT'):
                raise ValueError('Invalid evaluation input fixture; existing data not modified')
            rows.append(row)
        return rows

    def insert(self, table, rows):
        if table != TABLE:
            raise ValueError('Only synthetic evaluation profile inputs may be inserted')
        expiry = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        records = []
        for r in rows:
            dataset, pid = r['dataset_id'], r['profile_id']
            records.append({'id': self.row_id(dataset, pid), 'run_label': self.run_label(dataset),
                            'dataset': dataset, 'system_variant': self.variant, 'schema_version': 'evaluation-profile-fixture-1',
                            'case_id': pid, 'verdict': None, 'outcome': 'TEMPORARY_PROFILE_INPUT',
                            'metrics': {'record_kind': 'temporary_profile_input',
                                        'evaluation_profile_input': {**r, 'expires_at': expiry}}})
        self.rest.insert(self.storage_table, records)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def expected_rows(packet):
    return [{'dataset_id': packet['dataset_id'], 'profile_id': p['profile_id'], 'label': p['label'],
             'profile': p['profile'], 'review_only_facts': p['review_only_facts'], 'as_of': packet['as_of'],
             'is_temporary': True} for p in packet['profiles']]


def verify(rows, packet, *, allow_missing=False):
    expected = {r['profile_id']: r for r in expected_rows(packet)}
    got = {}
    for row in rows:
        pid = row['profile_id']
        if pid in got or pid not in expected:
            raise ValueError('Unexpected or duplicate evaluation profile ID')
        if fingerprint({k: row.get(k) for k in expected[pid]}) != fingerprint(expected[pid]):
            raise ValueError(f'Stored profile differs from frozen packet: {pid}; not overwritten')
        if not row.get('expires_at'):
            raise ValueError(f'Temporary profile expiry missing: {pid}')
        expiry = datetime.fromisoformat(row['expires_at'].replace('Z', '+00:00'))
        if expiry <= datetime.now(timezone.utc):
            raise ValueError(f'Temporary profile expired: {pid}')
        got[pid] = row
    if not allow_missing and set(got) != set(expected):
        raise ValueError('Missing evaluation profiles; seed first')
    return got


def seed(client, packet):
    filters = {'dataset_id': 'eq.' + packet['dataset_id']}
    present = verify(client.select(TABLE, columns=FIELDS, filters=filters), packet, allow_missing=True)
    missing = [r for r in expected_rows(packet) if r['profile_id'] not in present]
    if missing:
        client.insert(TABLE, missing)
    stored = client.select(TABLE, columns=FIELDS, filters=filters)
    verify(stored, packet)
    return {'dataset_id': packet['dataset_id'], 'inserted': len(missing), 'verified': len(stored),
            'table': getattr(client, 'storage_table', TABLE), 'real_user_tables_touched': False}


def evaluate(client, packet):
    from graphrag.engine import Engine
    from graphrag.evaluator import Profile, evaluate_notice
    stored = client.select(TABLE, columns=FIELDS, filters={'dataset_id': 'eq.' + packet['dataset_id']})
    profiles = verify(stored, packet)
    as_of = date.fromisoformat(packet['as_of'])
    engine = Engine(as_of=as_of)
    if any(n['notice_id'] not in engine.by_id for n in packet['notices']):
        raise ValueError('Some frozen notices are missing from the current snapshot')
    # Guard against silently evaluating changed source text after the reviewer packet was frozen.
    current = {c['chunk_id']: c['text'] for c in engine.chunks}
    if any(current.get(c['chunk_id']) != c['text'] for n in packet['notices'] for c in n['chunks']):
        raise ValueError('Frozen notice source changed; version the evaluation instead of silently reusing it')
    rows = []
    for n in packet['notices']:
        for pid in n['profile_ids']:
            profile = Profile(**profiles[pid]['profile'])  # Fetched DB row owns the actual evaluator input.
            result = evaluate_notice(engine.by_id[n['notice_id']], profile, engine.rg, today=as_of)
            result['conditions'] = [asdict(c) for c in result['conditions']]
            rows.append({'judgment_id': n['case_id'] + '-' + pid, 'case_id': n['case_id'], 'profile_id': pid,
                         'input_profile_sha256': fingerprint(profiles[pid]['profile']), 'result': result})
    return {'dataset_id': packet['dataset_id'], 'as_of': str(as_of), 'profile_source': 'Supabase.' + getattr(client, 'storage_table', TABLE),
            'profile_rows_verified': len(profiles), 'judgment_count': len(rows), 'human_gold': False,
            'scope': 'Current service predictions for human review. Not blind labels or proven accuracy.',
            'review_only_facts_used_by_evaluator': False,
            'review_only_facts_note': 'Industry/tax review facts are not fields of the current Profile and are not silently passed to the evaluator.',
            'counts': dict(Counter(r['result']['verdict'] for r in rows)), 'predictions': rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['seed', 'evaluate'])
    ap.add_argument('--packet-dir', type=Path, default=PACKET_DIR)
    args = ap.parse_args()
    folder = args.packet_dir
    raw = (folder / 'packet.json').read_bytes()
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    if hashlib.sha256(raw).hexdigest() != manifest['packet_sha256']:
        raise SystemExit('Frozen packet hash mismatch')
    packet = json.loads(raw)
    from dotenv import dotenv_values
    client = SupabaseRest.from_env(dotenv_values(ROOT / '.env'))
    if client is None:
        raise SystemExit('Supabase connection is not configured')
    client = ExistingEvalRunsProfiles(client)
    try:
        result = seed(client, packet) if args.action == 'seed' else evaluate(client, packet)
    except SupabaseError as e:
        print(json.dumps({'table': getattr(client, 'storage_table', TABLE), 'http_status': e.status, 'code': e.code}))
        return 2
    except ValueError as e:
        print(str(e))
        return 2
    name = 'db_profile_seed_receipt.json' if args.action == 'seed' else 'service_predictions.json'
    (folder / name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'predictions'}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
