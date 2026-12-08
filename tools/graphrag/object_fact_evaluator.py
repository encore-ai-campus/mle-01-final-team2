"""Isolated reviewed object bindings. Never selects an object or promotes Gold."""
from datetime import date
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path

from api.schemas.eligibility import resolve_profile_fact_record
from .evaluator import SAT, UNSAT, UNK, combine
from .v4_track_runner import _evidence_is_verified
from .fact_policy import validate_fact, DECLARED_SOURCES

PINS = json.loads(Path(__file__).with_name('object_binding_pins.json').read_text(encoding='utf8'))
SITE_IDS = ['V4A:' + x for x in ('3C3B724845DC713FAE23F194', 'A5A84E0B773286BF4B67A8DD',
            'D9FC1F26A1340DAB29FFA3DD', '6341E3F0154575AC2B6FF451')]
ORG_IDS = ['V4A:' + x for x in ('AB1558F3ABC69E1977172D04', '4E1C0C0819279D6EEE8FB1E7', '1CCC51748D3B50D67EE1FEA5')]


OBJECT_SOURCES = {cid: DECLARED_SOURCES for cid in PINS}


def compare_fact(profile, fact_id, expected, *, notice_id, track_id, object_type, object_id,
                 today, operator='EQ', unit=None, issuer=None, certificate=False,
                 verified_fact_hashes=frozenset(), accepted_sources=DECLARED_SOURCES):
    """Explicit scope and date are mandatory; server trust is out of band."""
    if not isinstance(operator, str) or not isinstance(accepted_sources, (list, tuple, set, frozenset)):
        return UNK, 'invalid comparison contract'
    if type(today) is not date or type(object_id) is not str or not object_id.strip() or type(notice_id) is not str or type(object_type) is not str:
        return UNK, 'object or reference date unavailable'
    fact = resolve_profile_fact_record((profile.fact_contract or {}).get('facts') or [], fact_id=fact_id,
        notice_id=notice_id, track_id=track_id, object_type=object_type, object_id=object_id, as_of=today)
    if fact is None:
        return UNK, 'missing, conflicted, or ambiguous fact'
    invalid = validate_fact(fact, today, accepted_sources=accepted_sources, verified_hashes=verified_fact_hashes)
    if invalid:
        return UNK, invalid
    if unit and fact.get('unit') != unit:
        return UNK, 'unit mismatch'
    if issuer and fact.get('issuer') != issuer:
        return UNK, 'issuer mismatch'
    if certificate and type(fact.get('value')) is bool and fact['value'] is False:
        return UNSAT, 'explicit certificate absence'
    if certificate:
        try:
            start = date.fromisoformat(str(fact['valid_from']))
            end = date.fromisoformat(str(fact['valid_until']))
        except (KeyError, TypeError, ValueError):
            return UNK, 'certificate validity unavailable'
        if end < start:
            return UNK, 'invalid certificate validity'
        if today < start or today > end:
            return UNK, 'certificate expired or not yet valid'
    value = fact.get('value')
    if operator in {'LT', 'LTE', 'GT', 'GTE'}:
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            return UNK, 'invalid numeric fact'
        if type(expected) not in (int, float) or not math.isfinite(expected):
            return UNK, 'invalid numeric threshold'
        actual_number, threshold = Decimal(str(value)), Decimal(str(expected))
        matched = {'LT': actual_number < threshold, 'LTE': actual_number <= threshold,
                   'GT': actual_number > threshold, 'GTE': actual_number >= threshold}[operator]
    elif operator in {'DATE_LT', 'DATE_LTE'}:
        try:
            actual_date, expected_date = date.fromisoformat(str(value)), date.fromisoformat(str(expected))
        except (ValueError, TypeError):
            return UNK, 'invalid date comparison'
        matched = actual_date < expected_date if operator == 'DATE_LT' else actual_date <= expected_date
    elif operator == 'IN':
        if not isinstance(expected, list) or not expected or any(type(value) is not type(x) for x in expected):
            return UNK, 'invalid list comparison'
        matched = value in expected
    elif operator == 'EQ' and type(value) is type(expected):
        matched = value == expected
    else:
        return UNK, 'invalid comparison type'
    return (SAT if matched else UNSAT), 'explicit object fact comparison'


def evaluate_object_group(kind, atoms, evidence, profile, *, object_id, enterprise_id=None,
                          today, verified_fact_hashes=frozenset()):
    ids = SITE_IDS if kind == 'FACTORY' else ORG_IDS if kind == 'RESEARCH_ORG' else []
    if not ids:
        return {'status': UNK, 'reason': 'unsupported object group', 'conditions': []}
    rows = [atoms.get(cid) for cid in ids]
    for cid, atom in zip(ids, rows):
        if not atom or hashlib.sha256(json.dumps(atom, sort_keys=True, ensure_ascii=True).encode()).hexdigest() != PINS[cid]:
            return {'status': UNK, 'reason': 'server binding candidate mismatch', 'conditions': []}
        if not _evidence_is_verified(atom, atom['notice_id'], evidence):
            return {'status': UNK, 'reason': 'unverified source evidence', 'conditions': []}
    notice_id = rows[0]['notice_id']
    track = rows[0].get('track')
    if track:
        selections = [s for s in (profile.fact_contract or {}).get('track_selections', []) if s.get('notice_id') == notice_id]
        if len(selections) != 1 or selections[0].get('state') != 'PROVIDED' or selections[0].get('track_id') != track:
            return {'status': UNK, 'reason': 'notice-specific track selection unavailable', 'conditions': []}
    if kind in {'FACTORY', 'RESEARCH_ORG'}:
        linked, _ = compare_fact(profile, 'business_site.enterprise_id' if kind == 'FACTORY' else 'research_org.enterprise_id', enterprise_id,
            notice_id=notice_id, track_id=track, object_type=kind, object_id=object_id,
            today=today, verified_fact_hashes=verified_fact_hashes)
        if linked != SAT:
            return {'status': UNK, 'reason': 'enterprise-site affiliation unavailable or mismatched', 'conditions': []}
    base = dict(notice_id=notice_id, track_id=track, object_type=kind, object_id=object_id,
                today=today, verified_fact_hashes=verified_fact_hashes)
    if kind == 'FACTORY':
        specs = [('enterprise.manufacturing', True, dict(object_type='ENTERPRISE', object_id=enterprise_id)),
                 ('business_site.factory_registration', True, {}),
                 ('business_site.manufacturing_area', 500, dict(operator='LT', unit='M2')),
                 ('business_site.building_use', ['FACTORY', 'MANUFACTURING_PREMISES'], dict(operator='IN'))]
    else:
        specs = [('research_org.kind', 'RESEARCH_INSTITUTE', {}),
                 ('research_org.kind', 'DEDICATED_DEPARTMENT', {}),
                 ('certification.koita', True, dict(certificate=True, issuer='KOITA'))]
    results = []
    for cid, (fact_id, expected, extra) in zip(ids, specs):
        status, reason = compare_fact(profile, fact_id, expected, **{**base, **extra}, accepted_sources=OBJECT_SOURCES[cid])
        results.append(dict(condition_id=cid, status=status, reason=reason, strength='soft'))
    states = [r['status'] for r in results]
    status = (combine('AND', [states[0], combine('OR', [states[1], combine('AND', states[2:])])])
              if kind == 'FACTORY' else combine('AND', [combine('OR', states[:2]), states[2]]))
    return dict(status=status, conditions=results, object_id=object_id, notice_id=notice_id,
                notice_hold=any(a.get('notice_hold') for a in rows), whole_notice_verdict=None)
