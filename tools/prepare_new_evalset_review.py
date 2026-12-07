"""Freeze a new review version without changing operational schemas or labels."""
import csv
import hashlib
import json
import re
from collections import Counter
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
import openpyxl

ROOT=Path(__file__).resolve().parents[1]
OLD=ROOT/'data/eval/new_three_value_20261207'
OUT=ROOT/'data/eval/new_three_value_review_v2_20261207'

def jl(p):
    with p.open(encoding='utf-8') as f:
        for s in f:
            if s.strip(): yield json.loads(s)

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(name,rows):
    p=OUT/name
    data=''.join(json.dumps(r,ensure_ascii=False,default=str)+'\n' for r in rows)
    if p.exists() and p.read_text(encoding='utf-8')!=data: raise ValueError(f'Frozen file already exists with different content: {p}')
    p.write_text(data,encoding='utf-8')
def compact(s): return ''.join(str(s).split())

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    book=next((ROOT/'docs/reviews').glob('*2026-12-04.xlsx')); before=sha(book)
    w=openpyxl.load_workbook(book,read_only=True,data_only=True)
    rows=list(w['공고원문'].values); sources=[dict(zip(rows[6][1:],r[1:])) for r in rows[7:] if r[1]]
    dump('input_sections.jsonl',sources)
    ids={s['청크 ID'].split('#')[0] for s in sources}
    chunkids={s['청크 ID'] for s in sources}
    chunks=[r for r in jl(ROOT/'data/cleaned/20261129/chunks.jsonl') if r['chunk_id'] in chunkids]
    dump('input_chunks.jsonl',chunks)
    conditions=list(jl(OLD/'new_evalset_conditions_draft.jsonl'))
    verdicts=list(jl(OLD/'new_evalset_verdict_cases.jsonl'))
    records=[]; evidence=[]
    for c in conditions:
        cid=c['source_condition_id']; case=cid.split('-')[0]; q=c['evidence_quote']
        ss=[s for s in sources if s['공고번호']==case]
        matches=c['evidence_matches']; normalized=[]
        for s in ss:
            text=s['수집된 원문 그대로'] or ''
            if compact(q) in compact(text): normalized.append(s['청크 ID'])
        if len(matches)==1: cause='EXACT_SINGLE'
        elif len(matches)>1: cause='REPEATED_SOURCE_SECTIONS_SAME_QUOTE'
        elif normalized: cause='WHITESPACE_ONLY_DIFFERENCE'
        else: cause='CONTENT_OR_PARAPHRASE_DIFFERENCE_UNRESOLVED'
        # A nearest section is a navigation aid only, never accepted evidence.
        ranked=sorted([(SequenceMatcher(None,compact(q),compact(s['수집된 원문 그대로'] or '')).ratio(),s['청크 ID']) for s in ss],reverse=True)
        if len(matches)!=1:
            evidence.append(dict(condition_id=cid,notice_id=c['notice_id'],cause=cause,exact_matches=len(matches),exact_locations=json.dumps(matches,ensure_ascii=False),whitespace_equivalent_sections='|'.join(normalized),nearest_section_hint=ranked[0][1] if ranked else None,multiple_spans_needed='UNDETERMINED' if not matches else 'NO; repeated exact quote across sections',meaning_equivalence='NOT_ADJUDICATED' if not matches else 'IDENTICAL_QUOTE; surrounding scope still needs review',resolution='RETAIN_ALL_EXACT_LOCATIONS' if matches else 'HUMAN_SOURCE_COMPARISON_REQUIRED',review_status='UNREVIEWED'))
        flags=['READY_FOR_HUMAN_REVIEW','NEEDS_NORMALIZATION']
        if not matches: flags.append('NEEDS_EVIDENCE')
        if c.get('logic_and_exception_text'): flags.append('NEEDS_LOGIC_REVIEW')
        if case in {'N02','N08'}: flags.append('POSSIBLE_DATA_LEAKAGE')
        fields={k:('MAPPED_FROM_SOURCE' if c.get(k) is not None else 'UNRESOLVED_REQUIRES_HUMAN') for k in ['condition_type','attribute','operator','value','applicability_scope','reference_date']}
        c.update(field_conversion_status=fields,fulfillment_phase=None,logic_structure=None,logic_conversion_status='HUMAN_REVIEW_REQUIRED',source_evidence_classification=cause,evidence_references=matches,readiness_states=flags,structure_feasibility='HUMAN_SEMANTIC_MAPPING_REQUIRED',review_status='UNREVIEWED',operational_schema_compatible=False)
        records.append(c)
    dump('new_evalset_condition_review.jsonl',records)
    with (OUT/'new_evalset_evidence_review.csv').open('w',encoding='utf-8-sig',newline='') as f:
        wr=csv.DictWriter(f,fieldnames=list(evidence[0]));wr.writeheader();wr.writerows(evidence)
    profiles=[]
    for v in verdicts:
        p=v['profile_source']; text=p['상세 정보']; a=dict(v['profile_attributes']); extra={}
        for key,rx in [('business_location_text',r'사업장 소재지:\s*([^\n]+)'),('legal_form',r'사업자 형태:\s*([^/\n]+)'),('industry_text',r'업종:\s*([^\n]+)')]:
            m=re.search(rx,text); extra[key]=m.group(1).strip() if m else None
        if '사업 개시일: 사업자등록 전' in text: a['pre_founder']=True
        elif a.get('business_start_date'): a['pre_founder']=False
        for src,dst in [('birth_date','founder_age'),('business_start_date','business_age_years')]:
            if a.get(src):
                d=date.fromisoformat(a[src]); ref=date(2026,12,4)
                a[dst]=ref.year-d.year-((ref.month,ref.day)<(d.month,d.day))
        # Explicit empty list is justified only for the source's 'none' statement.
        if '추가 인증: 없음' in text: a['certifications']=[]
        extra['tax_arrears']=False if '국세·지방세 체납 없음' in text else None
        extra['closed_or_suspended']=False if '휴폐업 아님' in text else None
        flags=['READY_FOR_HUMAN_REVIEW','NEEDS_PROFILE_REVIEW']
        if v['case_id'] in {'N02','N08'}: flags.append('POSSIBLE_DATA_LEAKAGE')
        profiles.append(dict(profile_id=v['profile_id'],judgment_id=v['judgment_id'],notice_id=v['notice_id'],case_id=v['case_id'],engine_profile_draft=a,explicit_facts_outside_engine_or_unresolved=extra,source_profile=p,reference_date='2026-12-04',date_derived_fields='Completed calendar years at profile information date only; engine must use condition-specific date',unknown_policy='None=UNKNOWN; no absent facts inferred',readiness_states=flags,review_status='UNREVIEWED',conversion_feasibility='PARTIAL; region concept and legal form/industry semantics need adapter review',expected_verdict=v['overall'],expected_verdict_scope=v['label_scope']))
    dump('new_evalset_profile_review.jsonl',profiles)
    oldids={'BIZINFO:PBLN_000000000124589','BIZINFO:PBLN_000000000120481'}
    ns={r['notice_id']:r for r in jl(ROOT/'data/cleaned/20261129/notices.jsonl') if r['notice_id'] in ids|oldids}
    dup='# N02・N08 유사 사업 중복 검토\n\n제목 유사도는 같은 사업 확정 근거가 아니다. 두 공고는 검수가 끝날 때까지 평가 보류한다.\n'
    for case,oldid in [('N02','BIZINFO:PBLN_000000000124589'),('N08','BIZINFO:PBLN_000000000120481')]:
        new_id=next(s['청크 ID'].split('#')[0] for s in sources if s['공고번호']==case)
        dup+=f'\n## {case}: POSSIBLE_DATA_LEAKAGE — HOLD\n\n'
        for nid in [new_id,oldid]:
            r=ns.get(nid,{})
            dup+=f'### {nid}\n\n'
            for key in ['title','program_name','org_names','executor_org_name','application_start','application_end','eligibility_text','related_group_id']:
                dup+=f'- {key}: {json.dumps(r.get(key),ensure_ascii=False)}\n'
        dup+='\n사업 연도·회차는 위 제목과 원문에서 사람이 확인해야 한다. 별도 연도/회차 값을 자동 추론하지 않았다. 지원대상·실제 자격·기관·기간을 함께 검토하기 전 독립성을 승인하지 않는다.\n'
        if case=='N02':
            dup+='\n비교 결론: 신규는 경주시 화재보험료, 기존은 안동시 수출직불금으로 사업 목적·대상 지역·자격이 다르다. 수행기관은 같지만 동일 사업이라는 근거는 없다. 제목 유사도 경고는 동일 사업 확정으로 해석하면 안 된다. 모집 시작/종료는 구조화 필드에서 미확보이므로 원문 기간 구역을 함께 검수한다. 현재는 보수적 관리 보류이며 누출 확인 상태가 아니다.\n'
        else:
            dup+='\n비교 결론: 신규는 용인시 특례보증, 기존은 김포시 육성자금이다. 지역·근거 조례·요구 자격이 달라 동일 공고는 아니다. 중소기업 금융지원 계열의 일반 문구 유사성이 있을 수 있지만 동일 사업 계열 여부는 미확정이다. 모집 기간 구조화 값과 회차가 미확보라 추가 검수 전 보류한다.\n'
    (OUT/'new_evalset_duplicate_review.md').write_text(dup,encoding='utf-8')
    files={p.name:dict(sha256=sha(p),records=sum(1 for _ in p.open(encoding='utf-8-sig')) if p.suffix=='.jsonl' else None) for p in OUT.iterdir() if p.is_file() and p.name not in {'new_evalset_snapshot_manifest.json','new_evalset_readiness_report.md'}}
    manifest=dict(version='new-three-value-review-v2-20261207',created_date='2026-12-07',source_workbook=dict(path=str(book.relative_to(ROOT)),sha256=before),files=files,condition_schema='review-envelope-v2; draft target=condition-gold-review-v1.1; NOT validated operational Gold',profile_schema='review-envelope-v2; engine Profile fields from tools/graphrag/evaluator.py',profile_engine_source_sha256=sha(ROOT/'tools/graphrag/evaluator.py'),coordinates='section-local Unicode codepoints; end-exclusive',historical_snapshot_integrity='NOT_CERTIFIED',review_status='UNREVIEWED',official_scores_computed=False)
    (OUT/'new_evalset_snapshot_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    report=f'''# 신규 평가 투입 준비 상태\n\n74조건 및 60프로필/판정 사례를 별도 검수 버전으로 보존했다. 기존 운영 스키마와 분리된 관리 필드다.\n\n19건 근거 원인: {dict(Counter(r['cause'] for r in evidence))}\n\n74조건은 유형과 원문을 보존했으나 속성·값·연산자·대상·시점·논리 원자화는 사람 검수가 필요하다. 자동 의미 구조화를 확정하지 않았다. exact 근거가 없는 항목은 NEEDS_EVIDENCE로 유지한다. 복수 exact 구역은 모두 남겨 검수자가 선택하도록 했다. 근거 없는 multi-span을 생성하지 않았다.\n\n60프로필은 명시된 값과 날짜에서만 구조화했다. 연령/업력은 프로필 기준일의 만 연수이며 신청자격 기준일을 대신하지 않는다. 지역명·산업·법인/개인사업자 형태는 원문 사실로 보존했으며 엔진 concept 정규화는 NEEDS_PROFILE_REVIEW다. 정보 없음은 None/UNKNOWN, 명시적인 체납 없음/추가 인증 없음은 false/빈 목록으로 구분한다. 미충족 판정과 UNKNOWN을 혼동하지 않는다.\n\nN02/N08의 조건과 판정은 POSSIBLE_DATA_LEAKAGE로 표시하고 평가 투입을 보류했다. 다른 18공고도 독립 사람 검수와 조건/프로필 의미 매핑이 끝나기 전 공식 평가 READY로 승격하지 않는다. READY_FOR_HUMAN_REVIEW는 평가 승인 상태가 아니다.\n\n입력 스냅샷은 공고원문 128구역과 그 청크만 별도 고정했다. manifest는 현재 고정본 hash/행 수와 원본 엑셀 hash를 기록한다. 과거 snapshot의 무결성은 인증하지 않는다. 원본 엑셀 및 기존 Gold/평가 기준/입력 테스트/방식 A는 변경하지 않았고 B/C 운영 적용, 규칙 튜닝, 점수 산출은 하지 않았다.\n'''
    (OUT/'new_evalset_readiness_report.md').write_text(report,encoding='utf-8')
    assert sha(book)==before
    print(json.dumps(dict(conditions=len(records),profiles=len(profiles),evidence_review=len(evidence),causes=Counter(r['cause'] for r in evidence),snapshot_sections=len(sources),snapshot_chunks=len(chunks)),ensure_ascii=False))

if __name__=='__main__': main()
