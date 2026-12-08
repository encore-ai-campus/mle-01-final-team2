"""Reviewed enterprise facts, isolated from production notice evaluation."""
from datetime import date
import hashlib
import json
from pathlib import Path
from .evaluator import UNK, INVERT
from .object_fact_evaluator import compare_fact
from .v4_track_runner import _evidence_is_verified

BINDINGS = json.loads(Path(__file__).with_name('remaining_attribute_bindings.json').read_text(encoding='utf8'))


def evaluate_candidate(atom, evidence, profile, *, enterprise_id, today):
    if type(today) is not date or type(enterprise_id) is not str or not enterprise_id.strip() or not isinstance(atom, dict):
        return dict(condition_id=atom.get('condition_id') if isinstance(atom, dict) else None, status=UNK, raw_predicate_status=UNK, reason='invalid evaluation date/object/input', strength='soft')
    cid = atom.get('condition_id')
    binding = BINDINGS.get(cid)
    if not binding or hashlib.sha256(json.dumps(atom, sort_keys=True, ensure_ascii=True).encode()).hexdigest() != binding['hash']:
        return dict(condition_id=cid, status=UNK, raw_predicate_status=UNK, reason='no matching server binding', strength='soft')
    if not _evidence_is_verified(atom, atom['notice_id'], evidence):
        return dict(condition_id=cid, status=UNK, raw_predicate_status=UNK, reason='source evidence verification failed', strength='soft')
    track = atom.get('track')
    if track:
        choices = [s for s in (profile.fact_contract or {}).get('track_selections', []) if s.get('notice_id') == atom['notice_id']]
        if len(choices) != 1 or choices[0].get('track_id') != track or choices[0].get('state') != 'PROVIDED':
            return dict(condition_id=cid, status=UNK, raw_predicate_status=UNK, reason='track selection unavailable', strength='soft')
    # Legal form codes have a fixed contract; never infer form from company size.
    if binding['fact_id'] == 'enterprise.legal_form':
        from api.schemas.eligibility import resolve_profile_fact_record
        fact = resolve_profile_fact_record((profile.fact_contract or {}).get('facts') or [],
            fact_id=binding['fact_id'], notice_id=atom['notice_id'], track_id=track,
            object_type='ENTERPRISE', object_id=enterprise_id, as_of=today) if today else None
        if not fact or fact.get('code_system') != 'KR_LEGAL_FORM_V1':
            return dict(condition_id=cid, status=UNK, raw_predicate_status=UNK, reason='legal form code system unavailable', strength='soft')
    status, reason = compare_fact(profile, binding['fact_id'], binding['expected'],
        notice_id=atom['notice_id'], track_id=track, object_type='ENTERPRISE', object_id=enterprise_id,
        today=today, verified_fact_hashes=profile.verified_fact_hashes, accepted_sources=binding['accepted_source_kinds'])
    raw = status
    if atom.get('domain') in {'COMMON_EXCLUSION', 'TRACK_EXCLUSION'}:
        status = INVERT[status]
    return dict(condition_id=cid, status=status, raw_predicate_status=raw, reason=reason,
                strength='soft', whole_notice_verdict=None)
