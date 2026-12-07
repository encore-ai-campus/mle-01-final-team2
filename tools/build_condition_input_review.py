"""Build read-only input/coordinate audits and a PII-scrubbed human review pack."""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / 'data/eval/condition_review_30_20261207'
INPUTS = ROOT / 'data/condition_inputs/v1/20261125/extraction_inputs.jsonl'
SAMPLES = ROOT / 'data/condition_inputs/v1/20261125/representative_samples.jsonl'
PREDICTIONS = WORK / 'context_extraction_predictions.jsonl'
NOTICES = ROOT / 'data/normalized/v1/20261125_g2b/notices.jsonl'
REFS = ROOT / 'data/condition_inputs/v1/20261125/candidate_refs.jsonl'
BIZINFO_PARSED = ROOT / 'data/bizinfo/parsed/20261129_010916/notices.jsonl'
KSTARTUP_RAW = ROOT / 'data/kstartup/raw/kstartup_raw.jsonl'

EMAIL = re.compile(r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b')
PHONE = re.compile(r'(?<!\d)(?:\+?82[- .]?)?(?:0\d{1,2})[- .]?\d{3,4}[- .]?\d{4}(?!\d)')
SENSITIVE_URL = re.compile(r'(?i)([?&](?:servicekey|token|access_token|downloadtoken|signature|authorization)=)[^&#\s]+')
COMPLEX = re.compile(r'및|또는|혹은|중 하나|모두|동시에|단,|다만|제외|이내|미만|이상|초과|부터.{0,30}까지|기준|신청 이후|협약 이후')


def jl(path):
    with path.open(encoding='utf-8') as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def scrub(value):
    """Redact personal/contact data in reviewer-facing copies only."""
    if isinstance(value, str):
        value = EMAIL.sub('[REDACTED_EMAIL]', value)
        value = PHONE.sub('[REDACTED_PHONE]', value)
        value = SENSITIVE_URL.sub(r'\1[REDACTED]', value)
        return value
    if isinstance(value, list):
        return [scrub(x) for x in value]
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    return value


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def normalized_notice_map(ids):
    found = {}
    for row in jl(NOTICES):
        if row.get('notice_id') in ids:
            found[row['notice_id']] = row
            if len(found) == len(ids):
                break
    return found


def main():
    preds = list(jl(PREDICTIONS))
    dev = [r for r in preds if r['split'] == 'DEVELOPMENT']
    val = [r for r in preds if r['split'] == 'VALIDATION']
    all_ids = {r['notice_id'] for r in preds}
    notices = normalized_notice_map(all_ids)
    input_by_id = {r['notice_id']: r for r in jl(INPUTS) if r['notice_id'] in all_ids}

    # Review all existing legacy references for these 70 notices. Offsets always
    # refer to the stored input excerpt; source_position is retained separately.
    ref_rows = [r for r in jl(REFS) if r.get('notice_id') in all_ids]
    coord_rows = []
    for ref in ref_rows:
        nid = ref['notice_id']
        text = input_by_id[nid].get('raw_text') or ''
        quote = ref.get('evidence_text') or ''
        pos = ref.get('source_position')
        matches, start = [], 0
        if quote:
            while True:
                at = text.find(quote, start)
                if at < 0:
                    break
                matches.append(at)
                start = at + max(1, len(quote))
        source_pos_exact = isinstance(pos, int) and bool(quote) and text[pos:pos + len(quote)] == quote
        if not quote:
            status = 'MISSING_EVIDENCE_QUOTE'
        elif source_pos_exact:
            status = 'EXCERPT_EXACT_AT_SOURCE_POSITION'
        elif len(matches) == 1:
            status = 'EXACT_IN_EXCERPT_OTHER_POSITION'
        elif len(matches) > 1:
            status = 'MULTIPLE_EXACT_EXCERPT_MATCHES'
        else:
            status = 'NO_EXACT_MATCH_IN_EXCERPT'
        row = {
            'notice_id': nid, 'source_system': ref.get('source_system'),
            'candidate_ref': ref.get('candidate_ref'), 'attribute': ref.get('attribute'),
            'kind': ref.get('kind'), 'source_file': ref.get('source_file'),
            'source_field': ref.get('source_field'), 'source_position': pos,
            'source_coordinate_basis': 'UNKNOWN; legacy facts file is identified, but text stage/coordinate contract is not recorded',
            'evidence_quote_masked': scrub(quote), 'evidence_quote_source_length': len(quote),
            'evidence_quote_occurrences_in_input_excerpt': len(matches),
            'input_excerpt_match_start_positions': '|'.join(map(str, matches)),
            'source_position_exact_in_input_excerpt': source_pos_exact,
            'status': status, 'review_status': 'UNREVIEWED',
        }
        coord_rows.append(row)
    write_csv(WORK / 'evidence_coordinate_audit.csv', coord_rows, list(coord_rows[0]) if coord_rows else [])

    comp_rows = []
    for pred in preds:
        n = notices.get(pred['notice_id'], {})
        inp = input_by_id.get(pred['notice_id'], {})
        cond = n.get('condition_texts') or {}
        content = n.get('content') or {}
        attach = n.get('attachments') or {}
        elig = cond.get('eligibility') or {}
        raw = inp.get('raw_text') or ''
        body_texts = [v for v in content.values() if isinstance(v, str) and v.strip()]
        comp_rows.append({
            'notice_id': pred['notice_id'], 'source_system': pred['source_system'], 'split': pred['split'],
            'input_completeness_recorded': inp.get('completeness_status', pred.get('input_completeness', 'UNKNOWN')),
            'eligibility_source_status': elig.get('availability', 'UNKNOWN'),
            'eligibility_excerpt_chars': len(raw),
            'excerpt_equals_current_normalized_eligibility': raw == (elig.get('text') or ''),
            'supporting_body_text_available_in_evaluation_input': bool(body_texts),
            'excluded_condition_text_status': (cond.get('exclusion') or {}).get('availability', 'UNKNOWN'),
            'preference_condition_text_status': (cond.get('preference') or {}).get('availability', 'UNKNOWN'),
            'attachment_count': attach.get('count', 'UNKNOWN'),
            'attachment_text_extracted_count': attach.get('text_extracted', 'UNKNOWN'),
            'attachment_extraction_status': attach.get('extraction_status', 'UNKNOWN'),
            'external_reference_marker_seen': bool(re.search(r'법\s*제\s*\d|시행령|시행규칙|고시|지침|별표|별지', raw)),
            'external_document_coverage': 'NOT_CHECKED; source documents were not independently fetched',
            'mid_sentence_or_source_truncation': 'UNDETERMINED; excerpt has no independently verified source boundary',
            'evaluation_scope': 'Eligibility excerpt only; no whole-notice completeness claim',
            'evaluation_input_sufficient_for_full_eligibility_decision': 'NO/UNCONFIRMED',
            'review_status': 'UNREVIEWED',
        })
    write_csv(WORK / 'input_completeness_review.csv', comp_rows, list(comp_rows[0]))

    # Select from the existing 20-record EVALUATION pool only. No A/B/C outputs,
    # proxy annotations, Gold, or strict evaluation records are read here.
    sample_pool = [r for r in jl(SAMPLES) if r.get('split') == 'EVALUATION']
    by_id = {r['notice_id']: r for r in sample_pool}
    candidates = sample_pool
    selected = []
    for source in ('BIZINFO', 'KSTARTUP'):
        group = [r for r in candidates if r['source_system'] == source]
        tagged = []
        for r in group:
            n = notices.get(r['notice_id'], {})
            text = (n.get('condition_texts') or {}).get('eligibility', {}).get('text') or r.get('source_text') or ''
            complex_flag = bool(COMPLEX.search(text))
            tagged.append((r, text, complex_flag))
        simple = sorted((x for x in tagged if not x[2]), key=lambda x: (-len(x[1]), x[0]['notice_id']))
        complex_rows = sorted((x for x in tagged if x[2]), key=lambda x: (-len(x[1]), x[0]['notice_id']))
        # Target 2 apparent simple / 3 apparent composite cases per source where
        # available; this is a sampling heuristic, not adjudicated condition class.
        chosen = simple[:2] + complex_rows[:3]
        if len(chosen) < 5:
            used = {x[0]['notice_id'] for x in chosen}
            chosen += [x for x in sorted(tagged, key=lambda x: (-len(x[1]), x[0]['notice_id'])) if x[0]['notice_id'] not in used][:5-len(chosen)]
        selected.extend(chosen[:5])

    selected_ids = {x[0]['notice_id'] for x in selected}
    source_rows = {}
    for row in jl(BIZINFO_PARSED):
        if row.get('notice_id') in selected_ids:
            source_rows[row['notice_id']] = row
    for row in jl(KSTARTUP_RAW):
        nid = 'KSTARTUP:' + str(row.get('pbanc_sn') or '')
        if nid in selected_ids:
            source_rows[nid] = row

    with (WORK / 'human_review_sample_10.jsonl').open('w', encoding='utf-8', newline='\n') as f:
        for pred, eligibility, heuristic_complex in selected:
            n = notices.get(pred['notice_id'], {})
            c = n.get('condition_texts') or {}
            a = n.get('attachments') or {}
            source_row = source_rows.get(pred['notice_id'], {})
            if pred['source_system'] == 'BIZINFO':
                source_sections = {k: source_row.get(k) for k in ('summary', 'target_group_text', 'eligibility_criteria_text', 'bullet_blocks', 'notes')}
                source_url = source_row.get('detail_url')
            else:
                source_sections = {k: source_row.get(k) for k in ('pbanc_ctnt', 'aply_trgt', 'aply_trgt_ctnt', 'aply_excl_trgt_ctnt', 'prfn_matr', 'support_ctnt')}
                source_url = source_row.get('detl_pg_url') or source_row.get('biz_gdnc_url')
            sample = {
                'notice_id': pred['notice_id'], 'source_system': pred['source_system'],
                'title': scrub(n.get('title') or n.get('title_raw')),
                'source_snapshot': '20261125_g2b',
                'normalizer_version': n.get('normalizer_version'),
                'published_source_text': {
                    'eligibility_excerpt_masked': scrub(eligibility),
                    'eligibility_availability': (c.get('eligibility') or {}).get('availability', 'UNKNOWN'),
                    'exclusion_text_masked': scrub((c.get('exclusion') or {}).get('text')),
                    'exclusion_availability': (c.get('exclusion') or {}).get('availability', 'UNKNOWN'),
                    'preference_text_masked': scrub((c.get('preference') or {}).get('text')),
                    'preference_availability': (c.get('preference') or {}).get('availability', 'UNKNOWN'),
                },
                'local_source_record_sections_masked': scrub(source_sections),
                'official_notice_url': scrub(source_url),
                'official_page_retrieval_status': ('DETAIL_PAGE_CONTENT_OPENED; original attachments remain to be reviewed' if pred['source_system'] == 'BIZINFO' else 'PAGE_CONTENT_NOT_RELIABLY_RETRIEVED_BY_AVAILABLE_READER; use official URL and local API sections'),
                'full_original_notice_and_attachments_available_in_this_pack': False,
                'open_official_notice_and_review_attachments': True,
                'attachment_status': {k: a.get(k) for k in ('count', 'text_extracted', 'preview_only', 'collection_status', 'extraction_status', 'review_status')},
                'input_completeness': pred.get('input_completeness') or input_by_id.get(pred['notice_id'], {}).get('completeness_status', 'UNKNOWN'),
                'sampling_stratum_heuristic': 'APPARENT_COMPOSITE' if heuristic_complex else 'APPARENT_SIMPLE',
                'sampling_stratum_is_not_human_adjudication': True,
                'gold_status': 'NOT_CREATED',
                'gold_conditions': [],
                'condition_template_only_not_a_label': {
                    'condition_id': None, 'condition_type': None, 'attribute': None, 'value': None,
                    'operator': None, 'unit': None, 'applicability_target': None, 'reference_date': None,
                    'logic_group_id': None, 'and_or_operator': None, 'exception_scope': None,
                    'evidence_quote_in_masked_text': None, 'evidence_start_char_in_masked_text': None,
                    'evidence_end_char_in_masked_text': None, 'source_document_section_or_page': None,
                    'source_completeness': None, 'reviewer': None, 'reviewed_at': None,
                    'reviewer_note': None, 'review_status': 'UNREVIEWED',
                },
                'review_status': 'UNREVIEWED',
                'review_instruction': 'Use the official notice and attachments; do not use extraction predictions or proxy labels. If source material is unavailable, record unresolved rather than infer.',
            }
            f.write(json.dumps(sample, ensure_ascii=False, separators=(',', ':')) + '\n')

    print(json.dumps({
        'development': len(dev), 'evaluation': len(val),
        'completeness_rows': len(comp_rows), 'coordinate_rows': len(coord_rows),
        'coordinate_status_counts': dict(Counter(r['status'] for r in coord_rows)),
        'sample_count': len(selected),
        'sample_sources': dict(Counter(x[0]['source_system'] for x in selected)),
        'sample_strata': {f'{k[0]}:{k[1]}': v for k, v in Counter((x[0]['source_system'], 'APPARENT_COMPOSITE' if x[2] else 'APPARENT_SIMPLE') for x in selected).items()},
        'sample_ids': [x[0]['notice_id'] for x in selected],
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
