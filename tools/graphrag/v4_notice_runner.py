"""Read-only isolated v4 notice integration. No production API registration."""
from datetime import date
from .evaluator import SAT, UNSAT, UNK, INVERT, Profile, combine, evaluate_tree
from .regions import RegionGraph
from .v4_track_runner import (_validate_ast, _walk_ids, _adapt_reviewed_scalar,
                              _evaluate_with_source_trust, _evidence_is_verified, REVIEWED_RELATIONS)
from .profile_fact_bindings import PROFILE_FACT_BINDINGS
from .object_fact_evaluator import PINS, SITE_IDS, ORG_IDS, evaluate_object_group
from .remaining_attribute_evaluator import BINDINGS, evaluate_candidate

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


def preflight(notice, atoms):
    """Inspect all application and section contexts before any profile evaluation."""
    problems, contexts, references = [], {}, set()
    roots = [('application', notice.get('application_root'), None)]
    roots += [('track:' + t, root, t) for t, root in (notice.get('track_roots') or {}).items()]
    for domain in APPLICATION_DOMAINS:
        roots += [(domain, e.get('root'), e.get('track')) for e in notice.get('sections', {}).get(domain, [])]
    def visit(node, track, parity=0):
        if node.get('node_type') == 'CONDITION_REF':
            cid = node['condition_id']; references.add(cid)
            atom = atoms.get(cid)
            if atom is None or atom.get('notice_id') != notice['notice_id']:
                problems.append(dict(condition_id=cid, reason='missing or cross-notice reference'))
                return
            if track and atom.get('track') not in (None, track):
                problems.append(dict(condition_id=cid, reason='cross-track reference'))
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
    required = {cid for cid,a in atoms.items() if a.get('notice_id') == notice['notice_id'] and a.get('domain') in APPLICATION_DOMAINS}
    return dict(problems=problems, conflicting_ids=conflicts, referenced_ids=sorted(references),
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
    def normalized_root(node, hard=False):
        sig=signature(node)
        matches=[s for shape,s in section_nodes if shape==sig]
        if matches:
            statuses={s['hard_status'] if hard else s['status'] for s in matches}
            return next(iter(statuses)) if len(statuses)==1 else UNK
        union=notice.get('integrated_track_union_root')
        if union and sig==signature(union):
            return normalized_root(tracks[selected],hard) if selected in tracks else UNK
        if node.get('node_type')=='CONDITION_REF':
            atom=atoms.get(node['condition_id'],{})
            # An exclusion must be recognized at its composite section boundary.
            if atom.get('domain') in ('COMMON_EXCLUSION','TRACK_EXCLUSION'): return UNK
            r=atomic(node['condition_id'])
            return r['raw_predicate_status'] if not hard or r['strength']=='hard' else UNK
        values=[normalized_root(c,hard) for c in node['children']]
        return INVERT[values[0]] if node['operator']=='NOT' else combine(node['operator'],values)
    # Root ASTs in v4 contain raw exclusions. Aggregate section eligibility only
    # when there is explicit top-level reviewed metadata for the section relation.
    relation=notice.get('section_combination_operator')
    relation_confirmed=notice.get('section_combination_status') in REVIEWED_RELATIONS and relation in ('AND','OR')
    section_status=combine(relation,[s['status'] for s in sections]) if relation_confirmed else UNK
    hard_failure=any(s['hard_status']==UNSAT and s['independently_required'] for s in sections)
    if relation_confirmed and relation=='AND': hard_failure=hard_failure or any(s['hard_status']==UNSAT for s in sections)
    root_foreign_tracks=any(atoms.get(cid,{}).get('track') not in (None,selected)
                            for cid in ([] if root_errors else _walk_ids(notice['application_root'])))
    root_scope_confirmed=not root_foreign_tracks or bool(notice.get('integrated_track_union_root'))
    root_reviewed=root_relation.startswith('REVIEW_SPECIFIED_') and not root_errors and root_scope_confirmed
    application_status=normalized_root(notice['application_root']) if root_reviewed else UNK
    application_hard_status=normalized_root(notice['application_root'],True) if root_reviewed else UNK
    if root_reviewed:
        relation_confirmed=True
        section_status=application_status
        hard_failure=hard_failure or application_hard_status==UNSAT
    supported=[cid for cid,r in cache.items() if r.get('evaluator_executed')]
    unresolved=[cid for cid,r in cache.items() if r['raw_predicate_status']==UNK]
    sufficient=all(_evidence_is_verified(atoms[cid],notice['notice_id'],evidence) for cid in cache if cid in atoms)
    gates=dict(whole_notice_complete=notice.get('whole_notice_completeness_confirmed') is True,
               relation_confirmed=relation_confirmed,reference_date=type(today) is date,
               selected_track_valid=valid_selection,all_referenced_supported=not unresolved,
               root_scope_confirmed=root_scope_confirmed,
               evidence_verified=sufficient,ast_valid=not root_errors and not audit['problems'],
               no_unreferenced_required=not [cid for cid in audit['unreferenced_required_ids']
                                             if atoms[cid].get('track') in (None,selected)],
               hold_clear=notice.get('notice_hold') is not True,
               external_evidence_clear=not notice.get('sections',{}).get('UNRESOLVED_EVIDENCE'),
               gold_deferral_clear=notice.get('notice_label')!='N17')
    verdict='NOT_ELIGIBLE' if hard_failure and gates['hold_clear'] and gates['ast_valid'] else 'NEEDS_CHECK'
    if all(gates.values()) and section_status==SAT and cache: verdict='ELIGIBLE'
    return dict(notice_id=notice['notice_id'],notice_label=notice.get('notice_label'),verdict=verdict,
        selected_track=selected,root_relation_status=root_relation,section_eligibility_status=section_status,
        application_status=application_status,application_hard_status=application_hard_status,
        gates=gates,reasons=[k for k,v in gates.items() if not v],preflight=audit,
        binding_count=len(registry),integrated_executed_ids=sorted(supported),
        unknown_ids=sorted(unresolved),conditions=list(cache.values()),groups=groups,sections=sections,
        whole_notice_verdict=verdict,official_gold_promoted=False)
