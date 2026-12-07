"""Read-only workbook audit; emit isolated drafts, never ingest labels."""
import csv
import hashlib
import json
import re
from difflib import SequenceMatcher
from collections import Counter, defaultdict
from pathlib import Path
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
SOURCE = next((ROOT/'docs/reviews').glob('*2026-12-04.xlsx'))
OUT = ROOT/'data/eval/new_three_value_20261207'

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def jl(p):
    with p.open(encoding='utf-8') as f:
        for s in f:
            if s.strip(): yield json.loads(s)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    original_hash=digest(SOURCE)
    w=openpyxl.load_workbook(SOURCE,read_only=True,data_only=True)
    def table(name):
        rows=list(w[name].values); header=rows[6]
        return [dict(zip(header[1:],r[1:])) for r in rows[7:] if len(r)>1 and r[1] is not None]
    notices,conds,cases,profiles,sources=[table(n) for n in ['검수목록','조건입력','판정입력','프로필','공고원문']]
    issues=[]
    def issue(kind,key,detail): issues.append(dict(code=kind,record_id=key,detail=detail,review_status='UNREVIEWED'))
    ids={}
    for n in notices:
        chunks=[r['청크 ID'] for r in sources if r['공고번호']==n['공고번호'] and r.get('청크 ID')]
        full={c.split('#')[0] for c in chunks}
        ids[n['공고번호']]=next(iter(full)) if len(full)==1 else None
        if len(full)!=1: issue('NOTICE_ID_UNRESOLVED',n['공고번호'],str(full))
    for rows,key in [(notices,'공고번호'),(conds,'조건 ID'),(cases,'판정 ID'),(profiles,'신청자 ID')]:
        for k,v in Counter(r[key] for r in rows).items():
            if v>1: issue('DUPLICATE_ID',k,f'{key}: {v}')
    pmap={p['신청자 ID']:p for p in profiles}
    for pair,count in Counter((r['공고번호'],r['신청자 ID']) for r in cases).items():
        if count>1: issue('DUPLICATE_NOTICE_PROFILE_PAIR',str(pair),str(count))
    for r in conds+cases+sources:
        if r['공고번호'] not in ids: issue('ORPHAN_NOTICE',str(r),r['공고번호'])
    chunkpath=ROOT/'data/cleaned/20261129/chunks.jsonl'
    wanted={s['청크 ID'] for s in sources}
    chunks={r['chunk_id']:r for r in jl(chunkpath) if r['chunk_id'] in wanted}
    chunk_status=Counter()
    for s in sources:
        ch=chunks.get(s['청크 ID'])
        state='EXACT' if ch and ch.get('text')==s.get('수집된 원문 그대로') else 'TEXT_DIFFERS' if ch else 'MISSING'
        chunk_status[state]+=1
        if state!='EXACT': issue('CHUNK_'+state,s['청크 ID'],'Workbook source section versus local cleaned/20261129 chunk')
    drafts=[]
    for c in conds:
        quote=c['조건 원문 인용'] or ''; matches=[]
        for s in sources:
            if s['공고번호']!=c['공고번호']: continue
            text=s['收集原文'] if '收集原文' in s else s.get('수집된 원문 그대로') or ''
            for m in re.finditer(re.escape(quote),text) if quote else []:
                matches.append(dict(chunk_id=s['청크 ID'],source_section=s['원문 구역'],start_char=m.start(),end_char=m.end(),coordinate_basis='WORKBOOK_COLLECTED_SECTION',text_sha256=hashlib.sha256(text.encode()).hexdigest()))
        if len(matches)!=1: issue('EVIDENCE_NOT_UNIQUE_EXACT',c['조건 ID'],f'exact matches={len(matches)}')
        issue('STRUCTURED_MAPPING_REQUIRED',c['조건 ID'],'attribute/value/operator/target and logic require source-based adjudication; no extraction predictions used')
        drafts.append(dict(source_condition_id=c['조건 ID'],notice_id=ids.get(c['공고번호']),condition_type={'자격':'ELIGIBILITY','제외':'EXCLUSION','우대':'PREFERENCE'}.get(c['종류'],'UNCLASSIFIED'),attribute=None,field=None,operator=None,value=None,applicability_scope=None,reference_date=None,reference_date_text=c['기준일 표현'],logic_and_exception_text=c['조건 연결 또는 예외'],evidence_quote=quote,evidence_matches=matches,source_note=c['검수 메모'],review_status='UNREVIEWED',conversion_status='DRAFT_NOT_SCHEMA_READY'))
    verdicts=[]; mapping={'충족':'ELIGIBLE','미충족':'NOT_ELIGIBLE','확인필요':'NEEDS_CHECK'}
    for c in cases:
        pid=c['신청자 ID']; p=pmap.get(pid)
        if p is None: issue('ORPHAN_PROFILE',c['판정 ID'],pid)
        label=c['시스템 판정 초안']
        if label not in mapping: issue('UNSUPPORTED_VERDICT',c['판정 ID'],str(label))
        attributes={k:None for k in ['region','business_age_years','pre_founder','founder_age','applicant_type','sme_facts','sme_status','sme_cert_valid_until','business_start_date','birth_date','business_types','certifications','employees','revenue_krw']}
        text=(p or {}).get('상세 정보') or ''
        for key,pattern in [('business_start_date',r'사업 개시일:\s*(\d{4}-\d{2}-\d{2})'),('birth_date',r'대표자 생년월일:\s*(\d{4}-\d{2}-\d{2})'),('sme_cert_valid_until',r'중소기업확인서: 보유,\s*(\d{4}-\d{2}-\d{2})')]:
            m=re.search(pattern,text)
            if m: attributes[key]=m.group(1)
        for key,pattern in [('employees',r'근로자\s*([\d,]+)명'),('revenue_krw',r'매출\s*([\d,]+)원')]:
            m=re.search(pattern,text)
            if m: attributes[key]=int(m.group(1).replace(',',''))
        if '중소기업확인서: 보유' in text: attributes['sme_status']='certified'
        issue('PROFILE_PARTIAL_MAPPING',pid,'Explicit date/count/amount/certificate facts mapped; region/type/industry/tax and other text require adapter review. None=UNKNOWN')
        verdicts.append(dict(judgment_id=c['판정 ID'],case_id=c['공고번호'],notice_id=ids.get(c['공고번호']),profile_id=pid,profile_source=p,profile_attributes={},missing_attributes='UNKNOWN',profile_conversion_status='FREE_TEXT_REQUIRES_TYPED_PROFILE_ADAPTER',overall=mapping.get(label),unknown_reason=c['확인 필요 이유'],reason=c['판정 근거 (수정 가능)'],evidence=c['근거 구역 또는 인용'],review_status=c['검수 선택'],label_scope='PROVIDED_MATERIALS_ONLY',independent_human_review='NOT_ESTABLISHED',review_provenance='WORKBOOK_USER_BATCH_CONFIRMATION_AND_AI_DRAFT',source_workbook_sha256=original_hash))
        verdicts[-1]['profile_attributes']=attributes
    prior=list(jl(ROOT/'data/eval/condition_review_30_20261207/context_extraction_predictions.jsonl'))
    goldpath=ROOT/'data/eval/gold30_extraction_baseline_20261128.json'
    gold=json.loads(goldpath.read_text(encoding='utf-8')); goldtext=json.dumps(gold)
    overlaps=[]
    old_ids={r['notice_id'] for r in prior}|set(re.findall(r'(?:BIZINFO:PBLN_\d+|KSTARTUP:\d+)',goldtext))
    titlemap={r['notice_id']:r.get('title','') for r in jl(ROOT/'data/condition_inputs/v1/20261125/extraction_inputs.jsonl') if r['notice_id'] in old_ids}
    def titlekey(t): return re.sub(r'[^a-z0-9가-힣]','',str(t).lower())
    for n in notices:
        nid=ids[n['공고번호']]
        for group, pool in [('gold30',set(re.findall(r'(?:BIZINFO:PBLN_\d+|KSTARTUP:\d+)',goldtext))),('development50',{r['notice_id'] for r in prior if r['split']=='DEVELOPMENT'}),('validation20',{r['notice_id'] for r in prior if r['split']=='VALIDATION'})]:
            ranked=sorted([(SequenceMatcher(None,titlekey(n['공고 제목']),titlekey(titlemap.get(x,''))).ratio(),x) for x in pool],reverse=True)
            score,nearest=ranked[0] if ranked else (0,None)
            overlaps.append(dict(case_id=n['공고번호'],notice_id=nid,comparison_set=group,id_overlap=nid in pool,title=n['공고 제목'],nearest_other_notice_id=nearest,title_similarity=round(score,4),semantic_duplicate_status='POSSIBLE_DUPLICATE_REVIEW' if score>=0.65 else 'NO_HIGH_TITLE_SIMILARITY; semantic duplication not ruled out'))
            if score>=0.65: issue('POSSIBLE_PROJECT_DUPLICATE',n['공고번호'],f'{group}: {nearest}; title similarity={score:.4f}')
    for i,n in enumerate(notices):
        for other in notices[i+1:]:
            score=SequenceMatcher(None,titlekey(n['공고 제목']),titlekey(other['공고 제목'])).ratio()
            if score>=0.65: issue('NEW_SET_PROJECT_DUPLICATE_SUSPECT',n['공고번호'],f"{other['공고번호']}: title similarity={score:.4f}")
    def write_jsonl(name,rows):
        (OUT/name).write_text(''.join(json.dumps(r,ensure_ascii=False,default=str)+'\n' for r in rows),encoding='utf-8')
    def write_csv(name,rows):
        with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
            d=csv.DictWriter(f,fieldnames=list(rows[0]));d.writeheader();d.writerows(rows)
    write_jsonl('new_evalset_conditions_draft.jsonl',drafts)
    write_jsonl('new_evalset_verdict_cases.jsonl',verdicts)
    write_csv('new_evalset_overlap_report.csv',overlaps)
    write_csv('new_evalset_conversion_issues.csv',issues)
    report=f'''# 신규 3값 평가셋 연계 검토\n\n원본: `{SOURCE.relative_to(ROOT)}`\nSHA-256: `{original_hash}`\n\n공고 {len(notices)}건, 판정 {len(cases)}건, 프로필 {len(profiles)}건, 조건 {len(conds)}건, 원문 구역 {len(sources)}건.\n\n오류/추가검수 코드: {dict(Counter(r['code'] for r in issues))}\nID 중복: {sum(r['code']=='DUPLICATE_ID' for r in issues)}건.\n기존 공고 ID 중복: {dict(Counter(r['comparison_set'] for r in overlaps if r['id_overlap']))}\n\n## 적용 가능 범위\n\n충족→ELIGIBLE, 미충족→NOT_ELIGIBLE, 확인필요→NEEDS_CHECK는 `tools/evaluate_reviewed_verdicts.py` 및 서비스 판정 코드와 대응한다. 조건 단위 SATISFIED/UNSATISFIED/UNKNOWN과는 다른 공고 판정 코드다.\n\n60건은 pairing과 기대 코드 보존이 가능하다. 프로필은 자유서술이며 typed Profile 자동 변환은 보류했다. 누락 정보를 UNKNOWN으로 유지하고 원문 프로필을 보존했다. 실제 평가기 실행용 packet/승인 provenance와 typed adapter 검증이 추가로 필요하다. 이번에는 평가를 실행하거나 점수를 산출하지 않았다.\n\n74조건은 유형과 원문 인용을 옮겼으나 복합 조건의 원자화, attribute/operator/value, 적용 대상, 날짜 및 AND/OR 예외 구조는 별도 검수가 필요하다. null은 부정이나 충족을 뜻하지 않는다. draft는 기존 condition-gold-review-v1.1 스키마에 바로 투입 가능한 Gold가 아니다.\n\n## 원문 및 검수 범위\n\n안내 시트에는 로컬 스냅샷 20261129 및 제공자료 기준 사용자 일괄 확인/AI 수정이 기록돼 있다. 원본 스냅샷 전체 파일과 그 기대 해시는 이 엑셀에서 인증되지 않는다. workbook SHA와 원문 구역 text SHA를 구분해서 보존했다. chunk ID 문자열이 있어도 로컬 원본 청크와 byte 동일성을 입증하지 않는다. 근거 좌표는 엑셀 공고원문의 해당 수집 구역 문자열 기준 Unicode code point, end-exclusive이며 전체 원문/다른 정제본의 좌표가 아니다.\n\n제공자료 사용자 확인은 기록대로 보존했다. 독립 사람 검수 및 공고·첨부 전체 확인은 NOT_ESTABLISHED다. 원문 인용의 exact mismatch/중복은 issues에 남겼으며 자동 정규화로 일치시키지 않았다.\n\n## 남은 장애 요소\n\n동일 사업의 다른 ID는 ID 비교만으로 배제할 수 없어 의미 중복은 미확정이다. 원본 snapshot hash 검증, 청크 원본 대조, typed profile mapping, 조건 원자화 및 독립 원문 검수 후 별도 평가 환경에서 재평가해야 한다. 기존 방식 A 및 strict 점수와 혼합하지 않으며 B/C 운영 적용이나 규칙 튜닝을 수행하지 않았다.\n'''
    report+='\n## 로컬 청크 및 유사 사업 검사\n\n'
    report+=f'20261129 청크 SHA-256: `{digest(chunkpath)}`. 엑셀 원문 구역과 청크 대조: {dict(chunk_status)}. 이는 현재 로컬 파일 hash이며, 생성 당시 기대 hash 일치는 미확인이다.\n\n'
    report+='기존 30/50/20 공고 및 신규 공고 사이의 제목 유사도를 계산했다. 0.65 이상은 동일 사업 가능성으로 issues에 기록했다. 제목 비교는 후보 탐색이며 사업 연도·차수·주관기관 원문 검토를 대체하지 않는다.\n'
    report+='\n프로필 변환 초안에는 원문에 명시된 사업개시일·생년월일·근로자수·매출액·확인서 보유/만료일만 부분 매핑했다. None은 UNKNOWN이다. 지역 concept ID, 기업유형·업종·체납 정보 등의 의미 매핑을 아직 완결하지 않아 실제 평가기 실행은 보류한다.\n'
    snapshot=ROOT/'data/cleaned/20261129/notices.jsonl'
    report+=f'\n현재 로컬 notices snapshot SHA-256: `{digest(snapshot)}`. 엑셀 생성 당시 기대 hash는 확보하지 못했으므로 동일 버전 인증은 미해결이다.\n'
    (OUT/'new_evalset_integrity_report.md').write_text(report,encoding='utf-8')
    assert digest(SOURCE)==original_hash
    print(json.dumps(dict(notices=len(notices),conditions=len(conds),cases=len(cases),profiles=len(profiles),issues=Counter(r['code'] for r in issues)),ensure_ascii=False))

if __name__=='__main__': main()
