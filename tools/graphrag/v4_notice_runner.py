"""Read-only isolated v4 notice integration. No production API registration."""
import hashlib
import json
from datetime import date

from .evaluator import INVERT, SAT, UNK, UNSAT, Profile, combine
from .object_fact_evaluator import ORG_IDS, PINS, SITE_IDS, evaluate_object_group
from .profile_fact_bindings import PROFILE_FACT_BINDINGS
from .regions import RegionGraph
from .remaining_attribute_evaluator import BINDINGS, evaluate_candidate
from .v4_track_runner import (
    REVIEWED_RELATIONS,
    _adapt_reviewed_scalar,
    _evaluate_with_source_trust,
    _evidence_is_verified,
    _refs_with_not_parity,
    _validate_ast,
    _walk_ids,
)

APPLICATION_DOMAINS = ('COMMON_REQUIRED', 'COMMON_EXCLUSION', 'TRACK_REQUIRED', 'TRACK_EXCLUSION',
                       'EXCEPTIONS', 'UNRESOLVED_EVIDENCE')


def binding_inventory():
    registry = {}
    for kind, rows in [('profile', PROFILE_FACT_BINDINGS), ('object', PINS), ('remaining', BINDINGS)]:
        for cid in rows:
            if cid in registry:
                raise ValueError('conflicting registered binding ID: ' + cid)
            registry[cid] = kind
    return registry


def _review_evidence_valid(value, evidence_index=None, notice_id=None):
    valid=(isinstance(value, dict)
            and value.get('status') == 'INDEPENDENTLY_VERIFIED'
            and isinstance(value.get('review_id'), str) and bool(value['review_id'].strip())
            and isinstance(value.get('reviewer_id'), str) and bool(value['reviewer_id'].strip())
            and isinstance(value.get('scope'), str) and bool(value['scope'].strip())
            and isinstance(value.get('evidence'), list) and bool(value['evidence'])
            and all(isinstance(x, dict) and isinstance(x.get('quote'), str) and bool(x['quote'].strip())
                    and isinstance(x.get('source_id'), str) and bool(x['source_id'].strip())
                    for x in value['evidence']))
    if not valid or evidence_index is None:
        return valid
    return all((chunk:=evidence_index.get(ref['source_id'])) is not None
               and chunk.get('notice_id')==notice_id
               and isinstance(chunk.get('text'),str) and ref['quote'] in chunk['text']
               for ref in value['evidence'])


def _review_cites_atoms(value, condition_ids, atoms):
    citations={(x['source_id'],x['quote']) for x in value.get('evidence', [])}
    required={(ref.get('chunk_id'),ref.get('evidence_quote'))
              for cid in condition_ids for ref in atoms.get(cid, {}).get('evidence', [])}
    return bool(required) and required.issubset(citations)


def _logic_version(notice):
    material={key:notice.get(key) for key in ('application_root','track_roots','integrated_track_union_root','sections')}
    payload=json.dumps(material,sort_keys=True,ensure_ascii=False,separators=(',',':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _completeness_review_valid(notice, atoms, evidence):
    review=notice.get('completeness_review')
    if not _review_evidence_valid(review,evidence,notice.get('notice_id')):
        return False
    required=set()
    for domain in APPLICATION_DOMAINS:
        for entry in notice.get('sections',{}).get(domain,[]):
            root=entry.get('root')
            if not _validate_ast(root):
                required.update(_walk_ids(root))
    if any(cid not in atoms or atoms[cid].get('notice_id')!=notice.get('notice_id') for cid in required):
        return False
    return (review.get('notice_id')==notice.get('notice_id')
            and review.get('scope')=='whole_notice_application'
            and set(review.get('condition_ids') or [])==required
            and bool(notice.get('version'))
            and review.get('source_version')==notice.get('version')
            and review.get('logic_version')==_logic_version(notice)
            and _review_cites_atoms(review,required,atoms))


def _track_union_is_valid(notice):
    """Only substitute a selected root when the union AST explicitly encodes every track."""
    tracks = notice.get('track_roots') or {}
    union = notice.get('integrated_track_union_root')
    if not tracks or union is None:
        return False
    if (notice.get('track_union_relation_status') not in REVIEWED_RELATIONS
            or notice.get('track_union_operator') != 'OR'
            or set(notice.get('track_union_track_ids') or []) != set(tracks)):
        return False
    if _validate_ast(union) or union.get('node_type') != 'LOGICAL_GROUP' or union.get('operator') != notice['track_union_operator']:
        return False
    def signature(node):
        return (node.get('node_type'), node.get('condition_id'), node.get('operator'),
                tuple(signature(child) for child in node.get('children', [])))
    return (len(union.get('children', [])) == len(tracks)
            and sorted(map(repr, (signature(x) for x in union['children'])))
            == sorted(map(repr, (signature(x) for x in tracks.values()))))


def preflight(notice, atoms):
    """Inspect all application and section contexts before any profile evaluation."""
    problems, contexts, references = [], {}, set()
    roots = [('application', notice.get('application_root'), None)]
    roots += [('track:' + t, root, t) for t, root in (notice.get('track_roots') or {}).items()]
    section_ids=[]
    for domain in APPLICATION_DOMAINS:
        for entry in notice.get('sections', {}).get(domain, []):
            sid=entry.get('section_id')
            section_ids.append(sid)
            if not isinstance(sid,str) or not sid.strip():
                problems.append({'section_id':sid,'reason':'missing section ID'})
            roots.append((domain,entry.get('root'),entry.get('track')))
    duplicates=sorted(x for x in set(section_ids) if x is not None and section_ids.count(x)>1)
    problems += [{'section_id':sid,'reason':'duplicate section ID'} for sid in duplicates]
    def visit(node, track, parity=0):
        if node.get('node_type') == 'CONDITION_REF':
            cid = node['condition_id']; references.add(cid)
            atom = atoms.get(cid)
            if atom is None or atom.get('notice_id') != notice['notice_id']:
                problems.append(dict(condition_id=cid, reason='missing or cross-notice reference'))
                return
            if track and atom.get('track') not in (None, track):
                problems.append(dict(condition_id=cid, reason='cross-track reference'))
            if label in APPLICATION_DOMAINS and atom.get('domain') != label:
                problems.append(dict(condition_id=cid,reason='condition domain differs from section domain'))
            context = (atom.get('track'), atom.get('applicability_scope'), atom.get('evaluation_phase'), parity,
                       node.get('object_id'), node.get('object_scope'), node.get('evaluation_phase'), node.get('track'))
            contexts.setdefault(cid, set()).add(context)
            return
        for child in node.get('children', []):
            visit(child, track, parity ^ (node.get('operator') == 'NOT'))
    for label, root, track in roots:
        errors = _validate_ast(root)
        if errors:
            problems.append(dict(root=label, reason='invalid AST: ' + '; '.join(errors)))
        else:
            visit(root, track)
    conflicts = sorted(cid for cid, cs in contexts.items() if len(cs) > 1)
    problems += [dict(condition_id=cid, reason='same ID context conflict across notice') for cid in conflicts]
    # Inactive atoms remain in the source inventory for provenance, but are no
    # longer outstanding application requirements.
    required = {cid for cid,a in atoms.items() if a.get('notice_id') == notice['notice_id']
                and a.get('domain') in APPLICATION_DOMAINS and a.get('active') is not False}
    return dict(problems=problems, conflicting_ids=conflicts,duplicate_section_ids=duplicates,referenced_ids=sorted(references),
                unreferenced_required_ids=sorted(required - references))


def evaluate_v4_notice(notice, atoms, evidence, profile: Profile, *, today,
                       enterprise_id=None, factory_id=None, research_org_id=None):
    registry = binding_inventory()
    audit = preflight(notice, atoms)
    conflicting = set(audit['conflicting_ids'])
    selections = [s for s in (profile.fact_contract or {}).get('track_selections', [])
                  if isinstance(s, dict) and s.get('notice_id') == notice['notice_id']]
    selected = selections[0].get('track_id') if len(selections) == 1 and selections[0].get('state') == 'PROVIDED' else None
    tracks = notice.get('track_roots') or {}
    valid_selection = not tracks or selected in tracks
    if tracks and not valid_selection: selected = None
    cache, groups = {}, []
    rg = RegionGraph()
    def unknown(cid, reason):
        atom = atoms.get(cid, {})
        return dict(condition_id=cid, raw_predicate_status=UNK, status=UNK, strength='soft',
                    reason=reason, evaluator_executed=False, evidence=atom.get('evidence', []))
    for kind, ids, obj in [('FACTORY', SITE_IDS, factory_id), ('RESEARCH_ORG', ORG_IDS, research_org_id)]:
        if not any(atoms.get(cid, {}).get('notice_id') == notice['notice_id'] for cid in ids): continue
        if atoms.get(ids[0],{}).get('track') not in (None, selected): continue
        if conflicting.intersection(ids):
            group = dict(status=UNK, reason='object group ID context conflict', conditions=[])
        elif obj is None or enterprise_id is None or type(today) is not date:
            group = dict(status=UNK, reason='explicit enterprise/object/reference date required', conditions=[])
        else:
            group = evaluate_object_group(kind, atoms, evidence, profile, object_id=obj, enterprise_id=enterprise_id,
                                          today=today, verified_fact_hashes=profile.verified_fact_hashes)
        groups.append(dict(kind=kind, condition_ids=ids, counted_as='subtree_once', **group))
        for cid in ids:
            row = next((r for r in group.get('conditions', []) if r['condition_id'] == cid), None)
            cache[cid] = ({**row, 'raw_predicate_status':row['status'], 'evaluator_executed':True,
                           'evidence':atoms[cid]['evidence'], 'owner_group':kind} if row else unknown(cid, group.get('reason', 'object group unresolved')))
    def atomic(cid):
        if cid in cache: return cache[cid]
        a = atoms.get(cid)
        if a and a.get('track') is not None and a['track'] != selected:
            return unknown(cid, 'unselected track is isolated; no evaluation or aggregation')
        if cid in conflicting: result = unknown(cid, 'same ID context conflict')
        elif not a or a.get('notice_id') != notice['notice_id']: result=unknown(cid, 'missing or cross-notice atom')
        elif a.get('track') is not None and a['track'] != selected: result=unknown(cid, 'unselected or invalid track')
        elif type(today) is not date: result=unknown(cid, 'reference date unavailable')
        elif a.get('evaluation_phase') != 'APPLICATION' or a.get('fulfillment_phase') != 'APPLICATION': result=unknown(cid, 'non-application or unresolved phase')
        elif cid in BINDINGS:
            r=evaluate_candidate(a, evidence, profile, enterprise_id=enterprise_id, today=today)
            result={**r,'evaluator_executed':True, 'evidence':a['evidence']}
        else:
            condition, blocked = _adapt_reviewed_scalar(a, selected_track=selected, negate=False, evidence_index=evidence)
            if blocked: result=unknown(cid, blocked)
            else:
                r=_evaluate_with_source_trust(condition, profile, rg, today)
                raw=INVERT[r.status] if condition.get('negate') else r.status
                result=dict(condition_id=cid, raw_predicate_status=raw, status=r.status, strength=r.strength,
                            reason=r.reason, evaluator_executed=True, evidence=a['evidence'])
        cache[cid]=result
        return result
    def tree(node):
        if node.get('node_type') == 'CONDITION_REF': return atomic(node['condition_id'])['raw_predicate_status']
        values=[tree(c) for c in node['children']]
        return INVERT[values[0]] if node['operator']=='NOT' else combine(node['operator'], values)
    def signature(node):
        if not isinstance(node,dict): return None
        if node.get('node_type')=='CONDITION_REF': return ('REF',node.get('condition_id'))
        return (node.get('operator'),tuple(signature(c) for c in node.get('children',[])))
    sections=[]
    section_nodes=[]
    for domain in APPLICATION_DOMAINS:
        for entry in notice.get('sections', {}).get(domain, []):
            if entry.get('track') and entry['track'] != selected: continue
            root=entry.get('root');errors=_validate_ast(root)
            ids=[] if errors else _walk_ids(root)
            reviewed=entry.get('semantic_relation_status') in REVIEWED_RELATIONS
            # Even partial relations retain atomic diagnostics; their group is UNKNOWN.
            for cid in ids: atomic(cid)
            raw=tree(root) if reviewed and not errors else UNK
            status=INVERT[raw] if domain in ('COMMON_EXCLUSION','TRACK_EXCLUSION') else raw
            strengths={atomic(cid)['strength'] for cid in ids}
            hard=status if strengths=={'hard'} and reviewed and not errors else UNK
            sections.append(dict(section_id=entry.get('section_id'), domain=domain, track=entry.get('track'),
                condition_ids=sorted(set(ids)), raw_predicate_status=raw,status=status,hard_status=hard,
                section_inverted=domain in ('COMMON_EXCLUSION','TRACK_EXCLUSION'),
                ancestor_not_parity={cid:sorted(values) for cid,values in _refs_with_not_parity(root).items()} if not errors else {},
                relation_status=entry.get('semantic_relation_status'),ast_errors=errors,
                independently_required=entry.get('independently_required') is True,
                reason='reviewed subtree' if reviewed and not errors else 'relation unresolved or malformed'))
            if not errors: section_nodes.append((signature(root),sections[-1]))
    # Visit root-only references without allowing unselected tracks into aggregation.
    for cid in audit['referenced_ids']:
        a=atoms.get(cid, {})
        if a.get('track') in (None,selected): atomic(cid)
    root_errors=_validate_ast(notice.get('application_root'))
    root_relation=notice.get('root_relation_status','')
    application_refs=[] if root_errors else _walk_ids(notice.get('application_root'))
    applicable_domains={'COMMON_REQUIRED','COMMON_EXCLUSION','TRACK_REQUIRED','TRACK_EXCLUSION'}
    expected_root_refs={cid for section in sections if section['domain'] in applicable_domains
                        for cid in section['condition_ids']}
    root_covers_sections=(len(application_refs)==len(set(application_refs))
                         and set(application_refs)==expected_root_refs)
    def normalized_root(node, hard=False):
        sig=signature(node)
        matches=[s for shape,s in section_nodes if shape==sig]
        if matches:
            matches=[s for s in matches if s['domain'] != 'EXCEPTIONS']
            if not matches: return UNK
            statuses={s['hard_status'] if hard else s['status'] for s in matches}
            return next(iter(statuses)) if len(statuses)==1 else UNK
        union=notice.get('integrated_track_union_root')
        if union and sig==signature(union):
            return normalized_root(tracks[selected],hard) if selected in tracks else UNK
        if node.get('node_type')=='CONDITION_REF':
            atom=atoms.get(node['condition_id'],{})
            # Exclusions and exceptions must be interpreted at their reviewed section boundary.
            if atom.get('domain') in ('COMMON_EXCLUSION','TRACK_EXCLUSION','EXCEPTIONS'): return UNK
            r=atomic(node['condition_id'])
            return r['raw_predicate_status'] if not hard or r['strength']=='hard' else UNK
        values=[normalized_root(c,hard) for c in node['children']]
        return INVERT[values[0]] if node['operator']=='NOT' else combine(node['operator'],values)
    exception_entries=notice.get('sections',{}).get('EXCEPTIONS') or []
    section_by_id={s['section_id']:s for s in sections if s.get('section_id')}
    exceptions_resolved=True
    for entry in exception_entries:
        target=section_by_id.get(entry.get('applies_to_section_id'))
        exception=section_by_id.get(entry.get('section_id'))
        valid_link=(entry.get('exception_relation_status') in REVIEWED_RELATIONS
                    and entry.get('exception_effect')=='OVERRIDE_EXCLUSION'
                    and target is not None and target['domain'] in ('COMMON_EXCLUSION','TRACK_EXCLUSION')
                    and target.get('relation_status') in REVIEWED_RELATIONS
                    and exception is not None and exception['relation_status'] in REVIEWED_RELATIONS
                    and target.get('track')==exception.get('track'))
        if not valid_link:
            exceptions_resolved=False
            continue
        if exception['status']==SAT:
            target['status']=SAT
            target['hard_status']=SAT if target['hard_status']==UNSAT else target['hard_status']
            target['exception_applied']=entry.get('section_id')
        elif exception['status']==UNK and target['status']==UNSAT:
            target['status']=UNK
            target['hard_status']=UNK
            target['exception_unresolved']=entry.get('section_id')
    # Root ASTs in v4 contain raw exclusions. Aggregate section eligibility only
    # when there is explicit top-level reviewed metadata for the section relation.
    relation=notice.get('section_combination_operator')
    relation_confirmed=notice.get('section_combination_status') in REVIEWED_RELATIONS and relation in ('AND','OR')
    section_relation_confirmed=relation_confirmed
    eligibility_sections=[s for s in sections if s['domain'] != 'EXCEPTIONS']
    section_status=combine(relation,[s['status'] for s in eligibility_sections]) if relation_confirmed else UNK
    def independently_proven_hard(section):
        if section['hard_status'] != UNSAT or not section['independently_required']:
            return False
        entry = next((e for e in notice.get('sections', {}).get(section['domain'], [])
                      if e.get('section_id') == section['section_id']), {})
        ids = section['condition_ids']
        review=entry.get('independent_requirement_review')
        if (not ids or not isinstance(entry.get('scope'), str) or not entry['scope'].strip()
                or not isinstance(entry.get('object_scope'), str) or not entry['object_scope'].strip()
                or not _review_evidence_valid(review,evidence,notice.get('notice_id'))
                or review.get('scope') != entry.get('scope')
                or not _review_cites_atoms(review, ids, atoms)):
            return False
        for cid in ids:
            atom = atoms.get(cid, {})
            if (atom.get('notice_id') != notice.get('notice_id')
                    or atom.get('evaluation_phase') != 'APPLICATION'
                    or atom.get('fulfillment_phase') != 'APPLICATION'
                    or atom.get('strength') != 'hard'
                    or not atom.get('applicability_scope')
                    or atom.get('applicability_scope') != entry.get('scope')
                    or atom.get('object_scope') != entry.get('object_scope')
                    or atom.get('domain') != section.get('domain')
                    or atom.get('track') not in (None, section.get('track'), selected)
                    or not _evidence_is_verified(atom, notice.get('notice_id'), evidence)):
                return False
        return type(today) is date and section.get('track') in (None, selected)

    proven_hard_sections=[s for s in sections if independently_proven_hard(s)]
    hard_failure=bool(proven_hard_sections)
    root_foreign_tracks=any(atoms.get(cid,{}).get('track') not in (None,selected)
                            for cid in ([] if root_errors else _walk_ids(notice['application_root'])))
    track_union_valid=_track_union_is_valid(notice)
    root_scope_confirmed=not root_foreign_tracks or track_union_valid
    root_exception_refs=any(atoms.get(cid,{}).get('domain')=='EXCEPTIONS'
                            for cid in ([] if root_errors else _walk_ids(notice['application_root'])))
    root_reviewed=(root_relation.startswith('REVIEW_SPECIFIED_') and not root_errors and root_covers_sections
                   and root_scope_confirmed and not root_exception_refs)
    application_status=normalized_root(notice['application_root']) if root_reviewed else UNK
    application_hard_status=normalized_root(notice['application_root'],True) if root_reviewed else UNK
    if root_reviewed:
        relation_confirmed=True
        if not relation:
            section_status=application_status
    supported=[cid for cid,r in cache.items() if r.get('evaluator_executed')]
    unresolved=[cid for cid,r in cache.items() if r['raw_predicate_status']==UNK]
    sufficient=all(_evidence_is_verified(atoms[cid],notice['notice_id'],evidence) for cid in cache if cid in atoms)
    sections_reviewed=all(s['relation_status'] in REVIEWED_RELATIONS for s in sections
                          if s['domain'] in applicable_domains | {'EXCEPTIONS'})
    root_relation_matches_sections=(not section_relation_confirmed
                                    or root_relation.endswith('_'+relation))
    gates=dict(whole_notice_complete=notice.get('whole_notice_completeness_confirmed') is True,
               completeness_independently_reviewed=_completeness_review_valid(notice,atoms,evidence),
               relation_confirmed=relation_confirmed,reference_date=type(today) is date,
               selected_track_valid=valid_selection,all_referenced_supported=not unresolved,
               root_scope_confirmed=root_scope_confirmed,
               application_root_covers_sections=root_covers_sections,
               required_sections_reviewed=sections_reviewed,
               root_relation_matches_sections=root_relation_matches_sections,
               evidence_verified=sufficient,ast_valid=not root_errors and not audit['problems'],
               no_unreferenced_required=not [cid for cid in audit['unreferenced_required_ids']
                                             if atoms[cid].get('track') in (None,selected)],
               hold_clear=notice.get('notice_hold') is not True,
               external_evidence_clear=not notice.get('sections',{}).get('UNRESOLVED_EVIDENCE'),
               exceptions_resolved=exceptions_resolved,
               gold_deferral_clear=notice.get('notice_label')!='N17')
    verdict=('NOT_ELIGIBLE' if hard_failure and gates['hold_clear'] and gates['ast_valid']
             and gates['reference_date'] and gates['selected_track_valid'] and gates['exceptions_resolved']
             else 'NEEDS_CHECK')
    if all(gates.values()) and section_status==SAT and cache: verdict='ELIGIBLE'
    return dict(notice_id=notice['notice_id'],notice_label=notice.get('notice_label'),verdict=verdict,
        selected_track=selected,root_relation_status=root_relation,section_eligibility_status=section_status,
        application_status=application_status,application_hard_status=application_hard_status,
        gates=gates,reasons=[k for k,v in gates.items() if not v],preflight=audit,
        binding_count=len(registry),integrated_executed_ids=sorted(supported),
        independently_verified_hard_failure_condition_ids=sorted({cid for s in proven_hard_sections for cid in s['condition_ids']}),
        unknown_ids=sorted(unresolved),conditions=list(cache.values()),groups=groups,sections=sections,
        whole_notice_verdict=verdict,official_gold_promoted=False)
