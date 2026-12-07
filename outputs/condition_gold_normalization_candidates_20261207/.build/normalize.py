"""Apply supplied human review instructions to isolated, unapproved candidates."""
import base64
import copy
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
import openpyxl

ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from tools.new_evalset_schema_adapter import validators,value_type,stable_gold_id
OUT=Path(__file__).resolve().parent.parent
V3=ROOT/'data/eval/new_three_value_review_v3_20261207';V2=ROOT/'data/eval/new_three_value_review_v2_20261207'
BOOK=ROOT/'outputs/new_condition_extraction_human_review_completed.xlsx'
GOLD=ROOT/'data/eval/new_condition_extraction_preflight_20261207/human_review/gold_coordinate_review_copy.jsonl'
def read(p):
    with p.open(encoding='utf-8') as f:return [json.loads(s) for s in f if s.strip()]
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def dump(name,rows):(OUT/name).write_text(''.join(json.dumps(r,ensure_ascii=False,sort_keys=True,default=str)+'\n' for r in rows),encoding='utf-8')
def csvout(name,rows):
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

# Explicit instructions in the completed workbook, not extraction rules.
# Null values/operators below remain unconfirmed rather than becoming booleans.
PATCHES={
 'N09-C02-A01':dict(applicability_scope='창업기업 트랙',reference_date_type='RULE',reference_date_text='보증신청 접수일',unit='YEAR'),
 'N16-C02-A02':dict(applicability_scope='대기업 소속 지사 또는 부설연구소 신청 트랙'),
 'N01-C03-A01':dict(applicability_scope='신청 당시 방송 가능 등급 이상 소상공인; 과거 규칙위반 이력만으로 제외하지 않음'),
 'N01-C04-A01':dict(condition_type='PREFERENCE',applicability_scope='라이브커머스 운영 가능 등급 소상공인 우대; 신청 필수조건 아님'),
 'N03-C01-A02':dict(operator='GTE',value=3,unit='MONTH',applicability_scope='대구광역시 동구 내 영업기간; 일반 업력 아님'),
 'N03-C02-A01':dict(operator='GTE',value=710,unit='POINT',applicability_scope='NICE 개인신용평점'),
 'N03-C02-A02':dict(operator='GTE',value=620,unit='POINT',applicability_scope='KCB 개인신용평점'),
 'N03-C03-A01':dict(applicability_scope='최근 3개월 이내 신용관리정보 등록 이력; 기준일 미확정'),
 'N03-C04-A01':dict(applicability_scope='당해연도 중앙부처 또는 지자체 정책자금 기수혜; 이전 연도만으로 제외 금지'),
 'N05-C01-A01':dict(applicability_scope='신청일 기준 유효한 GAP 인증 유지',reference_date_type='RULE',reference_date_text='신청일'),
 'N05-C02-A01':dict(condition_type='UNCLASSIFIED',operator=None,value=None,applicability_scope='신청인 주민등록 주소지에 따른 지원 관할 결정; 특정 지역 거주 제한 아님'),
 'N07-C02-A01':dict(operator='LT',value=50000000,unit='USD',applicability_scope='전년도 연간 총수출액; 지역 및 기업 규모와 AND'),
 'N07-C03-A01':dict(operator='GT',value=30000000,unit='USD',applicability_scope='단체보험 트랙의 전년도 또는 최근1년 직수출실적; 기간 선택기준 미확정'),
 'N11-C01-A02':dict(applicability_scope='입주자모집공고일 기준 창업기업 트랙의 중소기업기본법상 중소기업; 업력과 AND',reference_date_type='RULE',reference_date_text='입주자모집공고일'),
 'N12-C02-A01':dict(operator='LTE',value=7,unit='YEAR',reference_date_type='APPLICATION_END',reference_date_text='공고 마감일',applicability_scope='창업기업; 혁신적 기술 또는 서비스 보유와 AND'),
 'N15-C01-A03':dict(applicability_scope='기존기업 트랙; 법률 제2조 및 붙임2-1에 따른 1인 창조기업; 업력과 AND'),
 'N18-C03-A01':dict(operator=None,value=None,applicability_scope='주된 사업 활동 지역이 해외인 창업기업 후보; 사용자 해석; 대표자 국적 제한 추가 금지'),
 'N19-C04-A01':dict(condition_type='EXCLUSION',applicability_scope='지원 신청 콘텐츠; 기업 자체 신청 자격 제외와 구분'),
 'N19-C05-A01':dict(condition_type='EXCLUSION',applicability_scope='지원 신청 콘텐츠; 기업 자체 신청 자격 제외와 구분'),
 'N02-C01-A01':dict(applicability_scope='신청일 현재 지원 대상 사업장의 유효한 화재보장보험; 화재손해/화재배상 AND·OR 미확정',reference_date_type='RULE',reference_date_text='신청일'),
 'N02-C03-A01':dict(value='중소기업',applicability_scope='중소기업기본법상 중소기업; 다른 필수 자격과 AND'),
 'N02-C05-A01':dict(operator='LT',value=500,unit='m²',applicability_scope='공장등록 예외 분기: 제조시설 면적; 건축물관리대장 용도와 AND; 공장등록증 보유시 면적제한 미적용'),
 'N02-C05-A02':dict(operator='IN',value=['공장','제조업소'],applicability_scope='제조시설500m² 미만 공장등록 예외 분기 내 건축물관리대장 용도; 공장등록증 보유시 미적용'),
 'N08-C01-A01':dict(value='중소기업',applicability_scope='중소기업기본법 제2조 중소기업; 지역 요건과 AND'),
}
# Split only lists/alternatives expressly named in human reasons. Predicate
# descriptions are review metadata; absent boolean facts are never fabricated.
SPLITS={
 'N01-C07-A01':['휴업','폐업','부도','불공정 행위'],
 'N01-C08-A01':['금융기관 불량거래처 규제','국세 체납','지방세 체납'],
 'N02-C07-A01':['휴업','폐업','국세 체납','지방세 체납'],
 'N08-C04-A01':['국세 체납','지방세 체납'],
 'N12-C01-A01':['혁신적인 기술 보유','혁신적인 서비스 보유'],
 'N18-C02-A01':['한국 내 사업 설립 희망','한국 시장 진출 희망'],
 'N19-C02-A02':['제품 출시 준비','서비스 출시 준비'],
 'N19-C03-A01':['기업 관련 홍보 소재 보유','제품 관련 홍보 소재 보유','서비스 관련 홍보 소재 보유','사업성과 관련 홍보 소재 보유'],
 'N17-C01-A01':['소셜벤처기업 해당 여부','소셜벤처기업 판별결과 통지서 보유'],
 'N09-C03-A01':['벤처기업 인증 보유','인증 유효기간 미경과'],
}
EXPAND_SECTIONS={
 'N05-C03-A01':['att_exclusion@f0-354'],
 'N10-C02-A01':['eligibility_api'],
 'N14-C03-A01':['eligibility_api'],
 'N19-C03-A01':['eligibility_api'],
 'N02-C05-A02':['att_eligibility@f0-931'],
}

def main():
    protected={p:sha(p) for d in [V3,V2,ROOT/'data/eval/new_three_value_adapter_comparison_20261207',ROOT/'data/eval/new_condition_extraction_preflight_20261207/human_review',ROOT/'data/goldsets/conditions/v1.1/20261126/final30/development'] for p in d.iterdir() if p.is_file()}
    protected[BOOK]=sha(BOOK)
    for p in (ROOT/'schemas/conditions').glob('*.schema.json'):protected[p]=sha(p)
    protected[ROOT/'data/eval/gold30_extraction_baseline_20261128.json']=sha(ROOT/'data/eval/gold30_extraction_baseline_20261128.json')
    w=openpyxl.load_workbook(BOOK,data_only=True);ws=w.worksheets[1]
    header=list(ws.values)[6];rows=[dict(zip(header[1:],r[1:])) for r in list(ws.values)[7:] if r[1]]
    counts=Counter(r['승인 / 수정 / 보류'] for r in rows);assert counts=={'승인':38,'수정':55,'보류':10}
    assert len({r['원자 조건 ID'] for r in rows})==103
    atoms={a['atomic_condition_id']:a for a in read(V3/'new_evalset_atomic_conditions_draft.jsonl')};assert set(atoms)=={r['원자 조건 ID'] for r in rows}
    mapping={r['atomic_condition_id']:r for r in read(ROOT/'data/eval/new_three_value_adapter_comparison_20261207/id_mapping.jsonl')}
    oldgold={g['gold_condition_id']:g for g in read(GOLD)}
    sections=read(V2/'input_sections.jsonl');smap={s['청크 ID']:s for s in sections}
    vs=validators();envelopes=[];gold_candidates=[];idmap=[];gaps=[];validation=[]
    for r in rows:
        cid=r['원자 조건 ID'];before=copy.deepcopy(atoms[cid]);decision=r['승인 / 수정 / 보류'];reason=r['검수 사유'] or ''
        assert r['공고 ID']==before['notice_id'] and r['원본 조건 ID']==before['source_condition_id']
        excel=json.loads(r['기존 구조화 값'])
        assert all(before.get(k)==v for k,v in excel.items()),cid
        g0=oldgold.get(mapping[cid]['gold_condition_id'])
        views=[];base=copy.deepcopy(before);base['reference_date_type']='SPECIFIC_DATE' if base.get('reference_date') else 'UNKNOWN'
        patch=PATCHES.get(cid,{}) if decision=='수정' else {}
        base.update(patch)
        note=r.get('검수자 수정값(JSON)')
        if note:raise ValueError('Unexpected manual JSON requires explicit review before applying: '+cid)
        # Lists are categorical source facts, not asserted boolean outcomes.
        if decision=='수정' and cid=='N01-C05-A01':base.update(field='BUSINESS_TYPE',attribute='BUSINESS_TYPE',operator='IN',value=['대기업 프랜차이즈','중견기업 프랜차이즈'])
        if decision=='수정' and cid=='N10-C01-A01':base.update(field='APPLICANT_TYPE',attribute='APPLICANT_TYPE',operator='IN',value=['모범 중소기업인','모범 근로자','중소기업 육성공로자'],applicability_scope='개인 포상 트랙; 세부 자격 미확정')
        if decision=='수정' and cid=='N10-C02-A01':base.update(field='APPLICANT_TYPE',attribute='APPLICANT_TYPE',operator='IN',value=['중소기업 협동조합','중소기업 관련단체','중소기업 관련기관'],applicability_scope='단체 포상 트랙; 지원우수단체 자격과 AND; 세부 자격 미확정')
        if decision=='수정' and cid=='N14-C03-A01':
            # Whole permitted set cannot be closed while E/P subcodes are unknown.
            base.update(field='INDUSTRY',attribute='INDUSTRY',value=None,operator=None)
        terms=SPLITS.get(cid) if decision=='수정' else None
        for j,term in enumerate(terms or [None],1):
            candidate=copy.deepcopy(base);newid=cid if not terms else cid+f'-R{j:02}'
            candidate['atomic_condition_id']=newid
            if term:candidate['field']='QUALITATIVE_QUALIFICATION';candidate['attribute']='QUALITATIVE_QUALIFICATION';candidate['operator']=None;candidate['value']=None
            if cid=='N09-C03-A01' and term=='벤처기업 인증 보유':candidate.update(field='CERTIFICATION',attribute='CERTIFICATION',operator='EXISTS',value='벤처기업 인증')
            if cid=='N17-C01-A01' and term=='소셜벤처기업 판별결과 통지서 보유':candidate.update(field='CERTIFICATION',attribute='CERTIFICATION',operator='EXISTS',value='소셜벤처기업 판별결과 통지서')
            # Explicit role/time change proposals where the reviewer named them.
            if decision=='수정' and cid in {'N13-C02-A01','N13-C02-A02','N17-C04-A01','N17-C04-A02'}:
                candidate['requirement_kind']='FUTURE_FEASIBILITY' if cid.endswith('A01') else 'FULFILLMENT_OBLIGATION'
                candidate['fulfillment_phase']='POST_SELECTION' if cid.startswith('N17') else 'POST_MOVE_IN'
                candidate['evaluation_phase']='APPLICATION' if cid.endswith('A01') else candidate['fulfillment_phase']
            newg=copy.deepcopy(g0) if g0 else None
            evidence_changes=[]
            if newg:
                for field in ['condition_type','field','operator','value','unit','applicability_scope','reference_date','reference_date_type','fulfillment_phase','requirement_kind','evaluation_phase']:
                    if decision=='수정' and field in candidate:newg[field]=candidate[field]
                if decision=='수정':newg['category']=candidate['attribute'];newg['value_type']=value_type(candidate.get('value'))
                newg['gold_condition_id']=stable_gold_id(newid);newg['review_status']='UNREVIEWED';newg['decision_possible']=False;newg['facts_sufficient']=False
                # Only reviewer-requested expansion; all matching source sections
                # are retained, and an existing primary is never silently replaced.
                requested=EXPAND_SECTIONS.get(cid,[]) if decision=='수정' else []
                for section in sections:
                    expand_original=decision=='수정' and any(t in reason for t in ['인용 범위 확대','전체 근거 문장']) and section['청크 ID'] in {e['document_id'] for e in g0['evidence_references']}
                    if section['공고번호']!=cid[:3] or not (section['원문 구역'] in requested or expand_original):continue
                    text=section['수집된 원문 그대로'];ev=dict(role='CONTEXT',source_field=section['청크 ID']+':text',start_char=0,end_char=len(text),evidence_text=text,document_id=section['청크 ID'],evidence_id=None)
                    if ev not in newg['evidence_references']:newg['evidence_references'].append(ev);evidence_changes.append(ev)
                if cid.startswith(('N13-C02','N17-C04')) and decision=='수정':
                    newg['temporal_constraint']=dict(anchor_event='CONTRACT_SIGNING',fixed_reference_date=None,offset_value=30 if cid.startswith('N17') else 2,offset_unit='DAY' if cid.startswith('N17') else 'MONTH',operator='LTE',inclusive=True,applies_to=reason,anchor_date_known=False)
                if decision=='수정' and cid=='N09-C02-A01':newg['reference_date_type']='RULE';newg['reference_date']=None
                if decision=='수정' and cid=='N12-C02-A01':newg['reference_date_type']='APPLICATION_END';newg['reference_date']=None
                if decision=='수정':newg['structure_capable']=newg['operator'] is not None and newg['value'] is not None
                schema_errors=[dict(path='/'.join(map(str,e.absolute_path)),message=e.message) for e in vs['gold'].iter_errors(newg)]
                for ev in newg['evidence_references']:
                    assert ev['document_id'].split('#')[0]==before['notice_id'],newid
                    text=smap[ev['document_id']]['수집된 원문 그대로'];assert text[ev['start_char']:ev['end_char']]==ev['evidence_text'],newid
                if not schema_errors:gold_candidates.append(newg)
            else:schema_errors=[dict(path='evidence',message='Original Gold absent; do not manufacture evidence (N17-C05)')]
            unresolved=[]
            if decision=='보류':unresolved.append('HUMAN_HOLD: '+reason)
            if terms:unresolved.append('SPLIT_MINIMAL_EVIDENCE_SCOPE_REVIEW_REQUIRED; shared parent evidence preserved')
            if decision=='수정' and (not newg or newg.get('operator') is None or newg.get('value') is None):unresolved.append('STRUCTURED_PREDICATE_UNRESOLVED; reviewer narrative retained')
            if any(token in reason for token in ['미확정','확인 필요','사용자 해석','세부 기준']):unresolved.append('EXTERNAL_OR_INTERPRETATION_REVIEW: '+reason)
            if decision=='수정' and not any(candidate.get(k)!=before.get(k) for k in ['condition_type','field','operator','value','unit','applicability_scope','reference_date','fulfillment_phase','requirement_kind','evaluation_phase']) and not terms:unresolved.append('NO_UNAMBIGUOUS_FIELD_PATCH; reviewer instruction preserved without guessed values')
            relation_review=reason if any(s in reason for s in ['AND','OR','NOT','예외','분기','트랙','미적용','중복']) else None
            semantic_notes=dict(predicate_text=term or reason,source='HUMAN_REVIEW_REASON_ONLY',value_semantics_confirmed=False if unresolved or terms else None,logical_scope_text=relation_review,non_requirement_policy_candidate=cid=='N05-C02-A01')
            if cid=='N14-C03-A01':semantic_notes['industry_set_partial_proposal']=[dict(category='C',codes=[18,22,23,24,25,26,27,28,29,30,31,33]),dict(category='E',codes=None),dict(category='J',codes=[58,59,61,62,63]),dict(category='M',codes=[70,71,72,73]),dict(category='N',codes=[74,75,76]),dict(category='P',codes=None)]
            views.append(dict(candidate_atomic_condition_id=newid,structured_candidate=candidate,original_gold=g0,gold_candidate=newg,gold_schema_errors=schema_errors,split_predicate_text=term,split_relation='AND' if cid in {'N17-C01-A01','N09-C03-A01'} else 'OR' if terms else None,semantic_review_notes=semantic_notes,evidence_expansion=evidence_changes,unresolved=unresolved,relation_track_exception_note=relation_review,candidate_status='HELD' if decision=='보류' else 'PARTIAL_REQUIRES_CONFIRMATION' if unresolved else 'CANDIDATE_ONLY',review_status='UNREVIEWED'))
            idmap.append(dict(original_atomic_condition_id=cid,source_condition_id=before['source_condition_id'],candidate_atomic_condition_id=newid,original_gold_id=mapping[cid]['gold_condition_id'],candidate_gold_id=stable_gold_id(newid),notice_id=before['notice_id'],human_decision=decision,review_status='UNREVIEWED'))
            validation.append(dict(candidate_atomic_condition_id=newid,original_atomic_condition_id=cid,gold_schema_pass=not schema_errors,evidence_roundtrip='PASS' if newg else 'UNAVAILABLE',errors=json.dumps(schema_errors,ensure_ascii=False),review_status='UNREVIEWED'))
            if decision=='수정' and (unresolved or term or candidate['field']=='QUALITATIVE_QUALIFICATION'):
                gap='EXISTING_SCHEMA_PARTIAL_ENGINE_GAP' if newg and not schema_errors else 'SCHEMA_OR_EVIDENCE_GAP'
                if cid.startswith('N07'):detail='총수출액/직수출액 측정종류·USD·트랙별 기간 선택을 구분할 실행 계약 필요. 매출액으로 치환 금지.'
                elif cid=='N03-C01-A02':detail='일반 BUSINESS_AGE와 특정 지역 내 영업기간의 시작 사건/장소 범위가 다름. 기간 측정 basis 검토.'
                elif cid.startswith(('N09-C03','N05-C01','N11-C02','N17-C01')):detail='인증 종류·보유·발급기관·유효기간/판별결과를 독립 predicate로 표현할 계약 검토. EXISTS의 인증명 삭제 금지.'
                elif cid.startswith(('N13-C02','N17-C04')):detail='기존 requirement_kind/temporal_constraint로 시점 표현 가능. 이전 대상 역할·가능성과 이행 판정의 엔진 지원 검토.'
                elif cid=='N05-C02-A01':detail='주소는 관할 결정 정보. 자격판정에서의 비필수 정책 분류/제외 실행 계약 필요.'
                elif cid.startswith('N19'):detail='기업 자격과 신청 콘텐츠/홍보자료의 대상 scope 및 내용·권리 판정 predicate를 구분할 계약 검토.'
                elif cid=='N18-C03-A01':detail='일반 사업장 주소/대표자 국적과 기업 주활동지를 구분해야 함. 사용자 해석을 사실값으로 승인 금지.'
                elif cid in {'N14-C03-A01','N15-C01-A03'}:detail='기존 INDUSTRY/BUSINESS_TYPE shape로 표현 가능하지만 외부 코드/법정 범위 확보가 선행. 스키마 확장 필요로 단정하지 않음.'
                else:detail='기존 정성 field는 원문 보존 가능. 대상·사실·기간·트랙/예외를 기계 판정으로 연결할 계약은 미확정이며 단순 불리언 생성 금지.'
                gaps.append(dict(original_atomic_condition_id=cid,candidate_atomic_condition_id=newid,classification=gap,required_concept=term or reason,operational_schema_status='Shape representable; executable predicate semantics not confirmed' if newg and not schema_errors else 'Cannot produce compatible Gold',extension_needed='PROPOSED_REQUIREMENTS_ONLY; no schema fields added',additional_confirmation=detail,review_status='UNREVIEWED'))
        if decision=='승인':
            assert len(views)==1 and views[0]['structured_candidate']=={**before,'reference_date_type':'SPECIFIC_DATE' if before.get('reference_date') else 'UNKNOWN'}
        envelopes.append(dict(original_atomic_condition_id=cid,source_condition_id=before['source_condition_id'],notice_id=before['notice_id'],human_decision=decision,human_reason=reason,workbook_row=rows.index(r)+8,reviewer=r.get('검수자'),source_review_status=r['검수 상태'],review_provenance='USER_SUPPLIED_COMPLETED_WORKBOOK; reviewer identity blank if not supplied; no independent review certification added',original_structured=before,candidates=views,notice_hold=cid.startswith(('N02','N08')),formal_gold_approval_changed=False,review_status='UNREVIEWED'))
    assert len(envelopes)==103 and sum(e['human_decision']=='수정' for e in envelopes)==55
    assert len({r['candidate_atomic_condition_id'] for r in idmap})==len(idmap)
    allowed_fields=json.loads((ROOT/'configs/condition_field_map_v1.json').read_text(encoding='utf-8'))['fields']
    assert all(c['structured_candidate']['atomic_condition_id']==c['candidate_atomic_condition_id'] and c['structured_candidate']['field'] in allowed_fields for e in envelopes for c in e['candidates'])
    assert all(sha(p)==h for p,h in protected.items())
    dump('normalization_review_candidates.jsonl',envelopes);dump('gold_condition_candidates.jsonl',gold_candidates)
    csvout('candidate_id_mapping.csv',idmap);csvout('schema_extension_review.csv',gaps);csvout('schema_validation_results.csv',validation)
    summary=dict(original_conditions=103,review_counts=counts,candidate_conditions=len(idmap),gold_schema_pass=len(gold_candidates),gold_schema_unavailable=sum(not r['gold_schema_pass'] for r in validation),modified_sources=55,held_sources=10,approved_structures_retained=38,protected_file_count=len(protected),all_protected_hashes_unchanged=True,official_approval_changed=False,performance_evaluation_run=False)
    narrative_only=sum(e['human_decision']=='수정' and any(any('NO_UNAMBIGUOUS' in u for u in c['unresolved']) for c in e['candidates']) for e in envelopes)
    summary['narrative_only_unresolved_sources']=narrative_only
    summary['modified_sources_with_structural_or_split_candidates']=55-narrative_only
    report=f'''# 사람 검수 결과 정규화 후보 검증\n\n입력: outputs/new_condition_extraction_human_review_completed.xlsx (SHA-256 {sha(BOOK)})\n\n103 ID 전부 기존 원자 조건·공고·원본 조건 ID와 대응. 승인38/수정55/보류10 일치. 수정 JSON 칸은 모두 비어 있어 사람 검수 사유만으로 후보를 작성했다. 승인38건의 기존 구조화 값은 유지하고 논리·범위 의견을 sidecar에 보존했다. 보류10건은 그대로 보류했다.\n\n검증 집계: {json.dumps(summary,ensure_ascii=False,default=dict)}\n\nnormalization_review_candidates.jsonl은103개 원본별 수정 전후·근거·사유·후보·미확정 사항을 담는다. candidate_id_mapping.csv는 분할 ID 대응이다. gold_condition_candidates.jsonl은 Gold node 스키마를 통과한 초안이며 보류/승인 데이터도 보존용으로 포함한다. 각 레코드의 승인 여부는 반드시 원본별 ledger와 함께 해석한다. shape 통과는 의미 확정이나 공식 승인 아님. 누락 Gold는 별도 미해결로 유지하며 분모에서 삭제하지 않았다.\n\n수정55건에는 명시적 scope/date/unit 패치, 사람 의견의 OR/AND 목록 분할, 또는 구조화 불가 사유가 각각 기록돼 있다. 운영 field를 새로 만들지 않았다. 정성 요건/기업 본체와 콘텐츠의 구분/동구 내 영업기간/수출액 종류/보험 보장/법적 분류/관할 결정은 원문과 사람 의견을 보존하되 엔진 predicate 지원은 별도 검토가 필요하다. N14의 E/P 세부 업종코드를 임의 작성하지 않았고, 해당 목록은 미확정 설명으로 보존했다.\n\n원문 인용 확대 요청은 지정된 기존 원문 구역을 CONTEXT 근거로 추가해 모든 위치를 검증했다. PRIMARY를 임의 교체하지 않았다. 추가 조건의 정확한 최소 span은 추후 독립 확인해야 한다. N17-C05는 고정 근거 미확보를 유지한다. 외부 법령/첨부를 추정하지 않았다.\n\n원본 엑셀의 검수자 칸 및 검수 상태 UNREVIEWED를 그대로 기록했다. 이번 사용자 지시로 제공된 완료 검수 의견을 후보화했으며 공식 검수 상태나 기존 Gold 승인 상태는 변경하지 않았다. N02/N08 공고전체 HOLD 유지. 기존 v3/Adapter/고정원문/스키마/기준선 변경0건. 성능 평가를 실행하지 않았다.\n'''
    report+='\n## 수정55건 전후 비교\n\n|기존 원자ID|후보ID|운영 필드 변경|검수 사유 / 미확정|\n|---|---|---|---|\n'
    for e in envelopes:
        if e['human_decision']!='수정':continue
        before=e['original_structured'];diffs={}
        for c in e['candidates']:
            diffs[c['candidate_atomic_condition_id']]={k:dict(before=before.get(k),after=v) for k,v in c['structured_candidate'].items() if before.get(k)!=v}
        report+=f"|{e['original_atomic_condition_id']}|{', '.join(c['candidate_atomic_condition_id'] for c in e['candidates'])}|{json.dumps(diffs,ensure_ascii=False).replace('|','/')}|{e['human_reason'].replace('|','/')} {'; '.join(sorted({u for c in e['candidates'] for u in c['unresolved']})).replace('|','/')}|\n"
    report+='\n## 보류10건\n\n'+ '\n'.join('- '+e['original_atomic_condition_id']+': '+e['human_reason'] for e in envelopes if e['human_decision']=='보류')+'\n'
    (OUT/'normalization_validation_report.md').write_text(report,encoding='utf-8')
    manifest=dict(summary=summary,source_hashes={str(p.relative_to(ROOT)):h for p,h in protected.items()},output_hashes={p.name:sha(p) for p in OUT.iterdir() if p.is_file() and p.name!='candidate_manifest.json'},review_status='UNREVIEWED')
    (OUT/'candidate_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2,default=dict),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,default=dict))
if __name__=='__main__':main()
