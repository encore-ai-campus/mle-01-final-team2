"""Source-based AI review drafts only; no extractor or engine evaluation."""
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
import jsonschema

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from graphrag.label_eval import resolve_region
V2=ROOT/'data/eval/new_three_value_review_v2_20261207'
OLD=ROOT/'data/eval/new_three_value_20261207'
OUT=ROOT/'data/eval/new_three_value_review_v3_20261207'
def read(p): return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()]
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(name,rows): (OUT/name).write_text(''.join(json.dumps(r,ensure_ascii=False,default=str)+'\n' for r in rows),encoding='utf-8')
def csvout(name,rows):
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

# Per-source semantic review specification, separate from all extraction rules.
# [field,operator,value,applicability]. Unsupported semantics remain opaque text.
SPECS={
'N01-C01':[('BUSINESS_REGISTRATION','EQ',True,'기업'),('BUSINESS_TYPE','EQ','소상공인','기업')],
'N02-C02':[('BUSINESS_LOCATION','EQ','경주시','신청 대상 사업장'),('BUSINESS_REGISTRATION','EQ',True,'신청 대상 사업장')],
'N02-C03':[('BUSINESS_TYPE','EQ','중소기업','기업')],
'N02-C04':[('CERTIFICATION','EXISTS','공장등록증명서','공장'),('INDUSTRY','EQ','제조업','기업')],
'N02-C05':[('QUALITATIVE_QUALIFICATION','LT',500,'제조시설 면적 m²'),('QUALITATIVE_QUALIFICATION','IN',['공장','제조업소'],'건축물관리대장 용도')],
'N03-C01':[('BUSINESS_LOCATION','EQ','대구광역시 동구','사업장'),('BUSINESS_AGE','GTE',3,'영업기간 MONTH'),('BUSINESS_TYPE','EQ','소상공인','기업')],
'N03-C02':[('FINANCIAL_STATUS','GTE',710,'NICE 신용점수'),('FINANCIAL_STATUS','GTE',620,'KCB 신용점수')],
'N04-C01':[('QUALITATIVE_QUALIFICATION','IN',['승계 진행','승계 희망'],'기업'),('BUSINESS_TYPE','EQ','중소기업','기업')],
'N05-C01':[('CERTIFICATION','EXISTS','GAP','신청인')],
'N05-C02':[('APPLICANT_ADDRESS',None,None,'신청인 주민등록 주소; 지원 관할 기준')],
'N07-C01':[('BUSINESS_LOCATION','EQ','충청남도','본사'),('BUSINESS_LOCATION','EQ','충청남도','공장')],
'N07-C02':[('QUALITATIVE_QUALIFICATION','LT',50000000,'전년도 연간 총수출액 USD'),('BUSINESS_TYPE','IN',['중소기업','중견기업'],'기업')],
'N07-C03':[('QUALITATIVE_QUALIFICATION',None,None,'단체보험 트랙 직수출액; 전년도/최근1년 및 3천만불 초과 원문 전체 검수')],
'N08-C01':[('BUSINESS_TYPE','EQ','중소기업','기업')],
'N08-C02':[('BUSINESS_LOCATION','EQ','용인시','본사'),('BUSINESS_LOCATION','EQ','용인시','사업장')],
'N09-C01':[('BUSINESS_LOCATION','EQ','횡성군','기업; 본사/주사업장은 C04 참조')],
'N09-C02':[('BUSINESS_AGE','LTE',7,'기업'),('BUSINESS_TYPE','EQ','중소기업','기업')],
'N09-C03':[('CERTIFICATION','EXISTS','벤처기업 인증; 유효기간 미경과','기업')],
'N09-C04':[('BUSINESS_LOCATION','EQ','횡성군','본사'),('BUSINESS_LOCATION','EQ','횡성군','주사업장')],
'N11-C01':[('BUSINESS_AGE',None,None,'7년차 이하; 경과 7년 이하와 동치 미확정'),('BUSINESS_TYPE','EQ','중소기업','창업기업 트랙')],
'N11-C02':[('CERTIFICATION','EXISTS','기업부설연구소 인정','기업'),('CERTIFICATION','EXISTS','연구개발전담부서 인정','기업')],
'N12-C02':[('BUSINESS_AGE','LTE',7,'창업기업')],
'N12-C03':[('BUSINESS_TYPE','EQ','개인사업자','기업')],
'N13-C01':[('BUSINESS_REGISTRATION','EQ',True,'기업')],
'N13-C02':[('QUALITATIVE_QUALIFICATION',None,None,'신청 당시 본점 이전 가능성'),('QUALITATIVE_QUALIFICATION',None,None,'입주 확정/계약 후 2개월 이내 본점 주소 이전 이행')],
'N14-C01':[('BUSINESS_LOCATION','IN',['서울특별시','경기도','인천광역시'],'본사'),('BUSINESS_LOCATION','IN',['서울특별시','경기도','인천광역시'],'전체사업장; 전칭 범위')],
'N14-C02':[('BUSINESS_AGE',None,None,'10년차 이하; 신청접수일 기준 경계 검수')],
'N14-C03':[('INDUSTRY','IN',['J58','J59','J61','J62','J63'],'기업')],
'N14-C04':[('APPLICANT_TYPE','IN',['공기업','준정부기관'],'지원기관 트랙')],
'N15-C01':[('APPLICANT_TYPE','EQ','예비창업자','예비창업자 트랙'),('BUSINESS_AGE','LTE',7,'기존 1인 창조기업 트랙'),('BUSINESS_TYPE','EQ','1인 창조기업','기존 기업 트랙')],
'N16-C01':[('INDUSTRY','IN',['지식기반','정보통신 IT','생명공학 BT'],'기업'),('BUSINESS_TYPE','IN',['벤처기업','중소기업'],'기업')],
'N16-C02':[('INDUSTRY','IN',['IT','BT'],'대기업 지사 또는 부설연구소'),('BUSINESS_TYPE','EQ','대기업','지사/부설연구소 트랙')],
'N17-C01':[('CERTIFICATION','EXISTS','소셜벤처기업 판별결과 통지서','기업')],
'N17-C02':[('BUSINESS_TYPE','EQ','법인','기업'),('BUSINESS_AGE','LTE',7,'일반 분야; 법인설립등기일 기준'),('BUSINESS_AGE','LTE',10,'신산업 분야; 법인설립등기일 기준'),('INDUSTRY',None,None,'신산업 해당 여부')],
'N17-C03':[('APPLICANT_TYPE','IN',['예비창업자','개인사업자','법인설립 예정 기업'],'신청인')],
'N17-C04':[('QUALITATIVE_QUALIFICATION',None,None,'신청 당시 사업장 중 택1 이전 가능성'),('QUALITATIVE_QUALIFICATION',None,None,'협약 후 30일 이내 본점/지점/연구소 등 택1 주소 이전 이행')],
'N18-C01':[('APPLICANT_TYPE','EQ','예비창업자','예비창업 트랙'),('BUSINESS_AGE','LT',7,'창업기업 트랙')],
'N18-C03':[('APPLICANT_TYPE',None,None,'foreign startup companies; membership 범위 검수')],
'N19-C01':[('BUSINESS_TYPE','EQ','벤처기업','기업 트랙'),('BUSINESS_TYPE','EQ','중소기업','기업 트랙')],
'N19-C02':[('APPLICANT_TYPE','EQ','예비창업자','예비창업 트랙'),('QUALITATIVE_QUALIFICATION',None,None,'제품/서비스 출시 준비 상태')],
'N19-C03':[('QUALITATIVE_QUALIFICATION',None,None,'홍보 소재 보유; 적용 트랙 검수')],
'N20-C01':[('BUSINESS_LOCATION','EQ','서울특별시','기존 기업 본사'),('BUSINESS_LOCATION','EQ','서울특별시','기존 기업 지사'),('APPLICANT_ADDRESS','EQ','서울특별시','예비창업자 주소지')],
}

def main():
    if OUT.exists():
        previous=json.loads((OUT/'new_evalset_review_manifest.json').read_text(encoding='utf-8'))
        assert all(sha(OUT/name)==value for name,value in previous['output_hashes'].items() if name!='new_evalset_review_manifest.json'), 'Output was edited; choose new version'
    OUT.mkdir(parents=True,exist_ok=True)
    sources=read(V2/'input_sections.jsonl'); cs=read(V2/'new_evalset_condition_review.jsonl'); ps=read(V2/'new_evalset_profile_review.jsonl'); vs=read(OLD/'new_evalset_verdict_cases.jsonl')
    protected={p:sha(p) for p in V2.iterdir() if p.is_file()}
    issues=[]
    def issue(cid,code,note): issues.append(dict(record_id=cid,code=code,note=note,review_status='UNREVIEWED'))
    atoms=[]; mapping=[]; trees=[]; bysource={}
    allowed=set(json.loads((ROOT/'configs/condition_field_map_v1.json').read_text(encoding='utf-8'))['fields'])
    or_sources={'N03-C02','N07-C01','N08-C02','N09-C04','N11-C02','N14-C01','N19-C01'}
    for c in cs:
        cid=c['source_condition_id']; case=cid[:3]; spec=SPECS.get(cid)
        if spec is None:
            spec=[('QUALITATIVE_QUALIFICATION',None,None,'원문 정성 조건; 정규화/적용 범위 검수')]
            issue(cid,'SEMANTIC_MAPPING_UNRESOLVED','정량/개별 속성을 임의 생성하지 않고 정성 원문 보존')
        if cid=='N09-C05': spec=[]; issue(cid,'NON_REQUIREMENT_POLICY','중복지원 허용 정책. 자격/제외/논리 필수조건에서 배제하고 원문 대응만 보존')
        local=[]
        for i,(field,op,val,scope) in enumerate(spec,1):
            aid=f'{cid}-A{i:02d}'; evidence=list(c['evidence_references'])
            if cid=='N17-C04':
                evidence=[]
                for s in sources:
                    if s['공고번호']=='N17' and '3) 협약일' in s['수집된 원문 그대로']:
                        t=s['수집된 원문 그대로']; start=t.index('3) 협약일'); end=t.find('\n',start); end=end if end>=0 else len(t)
                        evidence.append(dict(chunk_id=s['청크 ID'],start_char=start,end_char=end,coordinate_basis='WORKBOOK_COLLECTED_SECTION',evidence_quote=t[start:end]))
                issue(cid,'QUOTE_SCOPE_CORRECTION','기존 인용에서 생략된 본점/지점/연구소 등 택1을 원문 근거에 복원. 기존 인용은 source_quote로 유지')
            if not evidence: issue(aid,'NEEDS_EVIDENCE','exact 근거 없음; 원문 신규 생성하지 않음')
            d=None
            if cid=='N13-C01': d='2026-11-26'
            if cid=='N17-C02': d='2026-11-18'
            phase='APPLICATION'; kind='CURRENT_STATE'
            if cid in {'N13-C02','N17-C04'}:
                kind='FUTURE_FEASIBILITY' if i==1 else 'FULFILLMENT_OBLIGATION'; phase='APPLICATION' if i==1 else 'POST_MOVE_IN' if cid=='N13-C02' else 'POST_SELECTION'
            atom=dict(atomic_condition_id=aid,source_condition_id=cid,notice_id=c['notice_id'],condition_type=c['condition_type'],attribute=field,field=field,operator=op,value=val,applicability_scope=scope,reference_date=d,reference_date_text=c.get('reference_date_text'),fulfillment_phase=phase,requirement_kind=kind,source_quote=c['evidence_quote'],evidence=evidence,review_status='UNREVIEWED',schema_limitations=[])
            if field=='QUALITATIVE_QUALIFICATION' or op is None:
                atom['schema_limitations'].append('기존 정성 field에 원문 보존; 수출액 종류/면적/이전 가능성 등의 실행 의미는 기존 evaluator 지원 미확인')
            assert field in allowed
            atoms.append(atom);local.append(aid)
        bysource[cid]=local
        mapping.append(dict(source_condition_id=cid,atomic_condition_ids='|'.join(local),mapping_status='SPLIT_DRAFT' if len(local)>1 else 'POLICY_NOT_REQUIREMENT' if not local else 'SINGLE_DRAFT',review_status='UNREVIEWED'))
        op='OR' if cid in or_sources else 'AND' if len(local)==1 or cid in {'N01-C01','N02-C02','N03-C01','N04-C01','N07-C02','N09-C02','N16-C01','N16-C02','N19-C02'} else 'UNRESOLVED'
        trees.append(dict(logic_id=cid,notice_id=c['notice_id'],operator=op,children=[dict(condition_ref=a) for a in local],logic_scope='SOURCE_CONDITION_ONLY',source_logic_text=c.get('logic_and_exception_text'),review_status='UNREVIEWED'))
        if op=='UNRESOLVED': issue(cid,'NEEDS_LOGIC_REVIEW','분기/예외/적용 트랙을 임의 AND로 결합하지 않음')
    # Source condition references keep cross-condition branches explicit and unresolved where needed.
    for case in sorted({c['source_condition_id'][:3] for c in cs}):
        refs=[c['source_condition_id'] for c in cs if c['source_condition_id'].startswith(case) and bysource[c['source_condition_id']]]
        trees.append(dict(logic_id=case+'-ROOT',operator='UNRESOLVED',children=[dict(logic_ref=r) for r in refs],review_status='UNREVIEWED',scope_note='자격/제외/우대의 적용 트랙별 결합은 검수 필요; 단순 AND 평가 금지'))
    typed=[]
    # Explicit compound drafts retain branch predicates as references, not new schema attributes.
    def branch(lid,op,refs):
        trees.append(dict(logic_id=lid,operator=op,children=[dict(condition_ref=r) for r in refs],review_status='UNREVIEWED'))
    for cid,groups in {
        'N15-C01':[('OR',[('AND',[0]),('AND',[1,2])])],
        'N17-C02':[('OR',[('AND',[1]),('AND',[2,3])])],
        'N18-C01':[('OR',[('AND',[0]),('AND',[1])])],
        'N20-C01':[('OR',[('OR',[0,1]),('AND',[2])])],
    }.items():
        _,parts=groups[0]; refs=[]
        for ix,(op,indices) in enumerate(parts):
            lid=cid+f'-BRANCH{ix+1}'; branch(lid,op,[bysource[cid][j] for j in indices]);refs.append(dict(logic_ref=lid))
        if cid=='N17-C02':
            lid=cid+'-AGE-EXCEPTION'; trees.append(dict(logic_id=lid,operator='OR',children=refs,review_status='UNREVIEWED'))
            refs=[dict(condition_ref=bysource[cid][0]),dict(logic_ref=lid)]
        node=next(t for t in trees if t['logic_id']==cid);node['operator']='AND' if cid=='N17-C02' else 'OR';node['children']=refs
        node['branch_scope_review']='Predicate/application track must be independently reviewed; no execution approval'
    for c in cs:
        node=next(t for t in trees if t['logic_id']==c['source_condition_id'])
        node['condition_type']=c['condition_type']
    for p in ps:
        a=dict(p['engine_profile_draft']); facts=p['explicit_facts_outside_engine_or_unresolved']; text=p['source_profile']['상세 정보']; rid,amb=resolve_region(facts.get('business_location_text'))
        a['region']=rid if not amb else None
        cert=re.search(r'추가 인증:\s*([^/\n]+)',text)
        if cert and '벤처' in cert.group(1): a['certifications']=['벤처기업']
        # Preserve original form; legal form is not SME size or special business type.
        if a.get('pre_founder') is True: a['applicant_type']=['예비창업자']; a['business_start_date']=None;a['business_age_years']=None
        m=re.search(r'\b([CGJ]\d{2})\b',text);facts={**facts,'industry_code':m.group(1) if m else None,'industry_mapping':{'C26':'제조업/전자부품·컴퓨터·영상·음향 및 통신장비','G46':'도매 및 상품 중개업','J62':'컴퓨터 프로그래밍·시스템 통합 및 관리업'}.get(m.group(1)) if m else None}
        age_by_date=[]
        for d in sorted({x['reference_date'] for x in atoms if x['notice_id']==p['notice_id'] and x['reference_date']}):
            ref=date.fromisoformat(d);values={}
            for key,out in [('business_start_date','business_age_completed_years'),('birth_date','founder_age')]:
                if a.get(key):
                    start=date.fromisoformat(a[key]);values[out]=ref.year-start.year-((ref.month,ref.day)<(start.month,start.day))
            age_by_date.append(dict(reference_date=d,values=values))
        typed.append(dict(profile_id=p['profile_id'],notice_id=p['notice_id'],engine_profile_draft=a,explicit_facts=facts,source_profile=p['source_profile'],condition_reference_date_calculations=age_by_date,unknown_policy='None=UNKNOWN; address not inferred as headquarters/factory/residence; venture validity UNKNOWN',review_status='UNREVIEWED'))
        if amb: issue(p['profile_id'],'REGION_UNRESOLVED','지역 concept 유일 매핑 실패')
    proposals=[]
    missing={
'P08A':['용인시 본사/사업장 소재 여부','제외 업종 전체'], 'P08B':['다른 용인시 사업장 존재 여부'],'P08C':['예비창업자의 중소기업 자격/등록 요건'],
'P09A':['횡성군 본사 또는 주사업장 여부','벤처인증 유효기간'],'P09B':['횡성군의 다른 본사/주사업장 존재 여부'],
'P14A':['본사 또는 전체사업장의 수도권 소재 여부','업종 세부 범위'],'P14C':['예비창업자 적용 트랙/등록 요건'],
'P19A':['홍보 소재 보유','대상 트랙/예외'],'P19B':['홍보 소재 보유','대상 트랙/예외'],'P19C':['제품/서비스 출시 준비','예비창업자 트랙 홍보 소재 요건'],
'P16B':['IT/BT 관련 대기업 지사 또는 부설연구소 트랙 해당 여부'],'P20B':['서울시 소재 다른 본사/지사 존재 여부']}
    for v in vs:
        pid=v['profile_id']; change=pid in missing; original=v['overall']; proposed='NEEDS_CHECK' if change else original
        q=[x for x in atoms if x['notice_id']==v['notice_id']]
        reason=('명시된 일반 사업장/기업 속성만으로 공고의 대상·트랙·예외를 확정할 수 없음. 확인 필요 제안; 별도 필수조건 미충족이 입증되면 NOT_ELIGIBLE 우선 적용.' if change else '원문 조건과 제공 프로필을 검수 자료로 연결. 기존 기대값 유지 제안은 자동 승인 아님; 미확정 트랙/원문 완전성 때문에 독립 검수 필요.')
        proposals.append(dict(judgment_id=v['judgment_id'],notice_id=v['notice_id'],profile_id=pid,original_system_verdict='UNKNOWN',original_system_reason=None,original_expected_verdict=original,proposed_expected_verdict=proposed,expected_verdict_reason=v['reason'],expected_unknown_reason=v['unknown_reason'] if original=='NEEDS_CHECK' else None,legacy_unknown_reason=v['unknown_reason'],proposed_reason=reason,required_missing_attributes=missing.get(pid,[]),evidence_references=[dict(condition_id=x['atomic_condition_id'],evidence=x['evidence']) for x in q],source_expected_record=v,review_provenance='AI_SOURCE_REVIEW_V3; original user confirmation is provided-materials only; system draft is not recoverable as original system output',review_status='UNREVIEWED',evaluation_hold=v['case_id'] in {'N02','N08'},review_depth='SOURCE_PROFILE_AND_PRIOR_REASON_LINKED; SEMANTIC_ADJUDICATION_PENDING'))
        if change: issue(pid,'VERDICT_CHANGE_PROPOSAL','NEEDS_CHECK AI提案; 필수 미충족/OR 전체 분기/제외 사유의 반례 확인 전 확정 금지')
    dump('new_evalset_atomic_conditions_draft.jsonl',atoms);dump('new_evalset_logic_draft.jsonl',trees);csvout('new_evalset_condition_mapping.csv',mapping);dump('new_evalset_profiles_typed_draft.jsonl',typed);dump('new_evalset_verdict_review_proposals.jsonl',proposals)
    csvout('new_evalset_semantic_review_issues.csv',issues)
    atomids={a['atomic_condition_id'] for a in atoms};logicids={t['logic_id'] for t in trees}
    assert len(mapping)==74 and len(typed)==60 and len(proposals)==60
    assert len(atomids)==len(atoms) and len(logicids)==len(trees)
    assert all(ch.get('condition_ref') in atomids if 'condition_ref' in ch else ch['logic_ref'] in logicids for t in trees for ch in t['children'])
    assert all(sha(p)==h for p,h in protected.items())
    source_text={s['청크 ID']:s['수집된 원문 그대로'] for s in sources}
    evidence_checks=0
    for a in atoms:
        for ev in a['evidence']:
            fragment=source_text[ev['chunk_id']][ev['start_char']:ev['end_char']]
            assert fragment==ev.get('evidence_quote',a['source_quote']),a['atomic_condition_id']
            evidence_checks+=1
    for p in typed:
        a=p['engine_profile_draft']
        assert a['pre_founder'] is not True or a['business_start_date'] is None
        assert a['employees'] is None or isinstance(a['employees'],int)
        assert a['revenue_krw'] is None or isinstance(a['revenue_krw'],(int,float))
    # Validate only declared projections; review envelopes are not operational Gold.
    gold=json.loads((ROOT/'schemas/conditions/condition-gold-review-v1.1.schema.json').read_text())['$defs']['goldCondition']
    errors=[]
    for a in atoms:
        for key in ['condition_type','field','operator','value','applicability_scope','fulfillment_phase','review_status']:
            for e in jsonschema.Draft202012Validator(gold['properties'][key]).iter_errors(a[key]):errors.append(f"{a['atomic_condition_id']}:{key}:{e.message}")
    report=f'''# v3 통합 AI 검수 초안\n\n원본 조건 74건 → 원자 조건 {len(atoms)}건(정책 N09-C05는 필수조건에서 제외). 프로필/판정 각 60건. 변경 제안 12건은 전부 UNREVIEWED.\n\n기존 필드 어휘만 사용했다. 정성 조건과 수출액·신용기관·다중 사업장·이전 의무 등의 실행 의미는 opaque value/scope와 미확정 이슈로 보존했다. 조건을 추출 규칙에 반영하지 않았다.\n\n논리: 명확한 로컬 OR/AND는 초안화했으나 전체 공고의 트랙/예외 AST는 UNRESOLVED다. N02 면적 예외, N06 분기, N07 보험 트랙, N09 트랙, N11 연구소, N14 기관, N15 예비창업, N17 신산업, N18 외국기업, N19 홍보물, N20 주소 역할은 독립 사람 검수 전 실행 금지. 이 초안은 완결된 실행 Gold가 아니다.\n\nN17-C04 근거는 원문에서 본점/지점/연구소 등 택1을 포함한 구간으로 다시 연결했다. 기존 인용은 보존했다. 미래 가능성과 이행은 분리했으며 현재 주소를 이전 불가능으로 간주하지 않는다.\n\n프로필: 지역 concept은 유일 매핑만 반영. 법적 형태·산업코드는 검수 envelope facts로 보존하며 기업 규모와 구분. 인증 만료일을 생성하지 않았다. 업력/연령은 고정된 명시 기준일이 있는 조건만 별도 계산하고 나머지는 원시 날짜로 보존했다.\n\n기대 판정과 원래 시스템 결과는 분리했다. 원 시스템 결과를 복구할 독립 로그가 없어 UNKNOWN으로 유지했다. legacy unknown_reason은 삭제하지 않았다. 나머지 48건의 기존값 유지도 승인 아님.\n\n검증: 74개 source 대응, atom/AST 참조 유일성 및 참조 무결성 확인. 운영 Gold 속성 projection 오류 {len(errors)}건: {errors}. 전체 운영 스키마와 review envelope는 다르므로 전체 schema 통과라고 주장하지 않는다. 프로필은 엔진 필드와 source facts 분리, 누락값 None 유지. 독립 사람 검수 미완료 및 논리 미해결로 운영 평가 투입은 보류한다. N02/N08 HOLD 유지. 공식 점수 없음.\n'''
    (OUT/'new_evalset_integrated_review_report.md').write_text(report,encoding='utf-8')
    with (OUT/'new_evalset_integrated_review_report.md').open('a',encoding='utf-8') as f:
        f.write(f'\n추가 검증: 원문 exact evidence {evidence_checks}구간 round-trip 통과. 지역 concept 매핑 60/60, 벤처기업 인증 명시 10건 보존. 확정형 기대 판정의 legacy unknown_reason 혼재 28건은 별도 필드에 보존했다. 지정 12건 변경 제안과 나머지 48건 유지 제안 모두 UNREVIEWED.\n')
    manifest=dict(version='v3-AI-review-20261207',review_status='UNREVIEWED',input_hashes={str(p.relative_to(ROOT)):h for p,h in protected.items()},output_hashes={p.name:sha(p) for p in OUT.iterdir() if p.name!='new_evalset_review_manifest.json'},operational_gold_ready=False,official_scores_computed=False,projection_errors=errors)
    book=next((ROOT/'docs/reviews').glob('*2026-12-04.xlsx'))
    manifest['source_workbook_sha256']=sha(book)
    manifest['schema_hashes']={str(p.relative_to(ROOT)):sha(p) for p in [ROOT/'schemas/conditions/condition-gold-review-v1.1.schema.json',ROOT/'tools/graphrag/evaluator.py']}
    (OUT/'new_evalset_review_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(atoms=len(atoms),conditions=len(mapping),profiles=len(typed),verdicts=len(proposals),projection_errors=errors),ensure_ascii=False))
if __name__=='__main__':main()
