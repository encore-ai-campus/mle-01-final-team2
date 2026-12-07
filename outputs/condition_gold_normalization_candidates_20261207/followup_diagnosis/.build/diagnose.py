"""Read-only normalization diagnosis. No candidate edits or scoring."""
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
import openpyxl

ROOT=Path(__file__).resolve().parents[4];sys.path.insert(0,str(ROOT))
from tools.new_evalset_schema_adapter import validators
P=ROOT/'outputs/condition_gold_normalization_candidates_20261207';OUT=P/'followup_diagnosis'
BOOK=ROOT/'outputs/new_condition_extraction_human_review_completed.xlsx'
V2=ROOT/'data/eval/new_three_value_review_v2_20261207';V3=ROOT/'data/eval/new_three_value_review_v3_20261207'
def read(p):
    with p.open(encoding='utf-8') as f:return [json.loads(s) for s in f if s.strip()]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def csvout(name,rs):
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rs[0]));w.writeheader();w.writerows(rs)

# Multi-label causes: FIELD, LOGIC, TRACK, EXCEPTION, TIME, EXTERNAL, OTHER.
# Schema limits below distinguish data-shape expressibility from execution.
ANALYSIS={
'N01-C02-A01':('FIELD|LOGIC|OTHER','온라인 판매 가능 제품 및 제조·판매·유통 관계','정성 field/논리로 원문 보존 가능; 제품·행위 predicate 미확정','원자 조건 분할 및 논리 구조 연결로 해결 가능; 기존 필드 활용 방식 개선 필요','온라인 판매 가능한 소비재/완제품과 제조·판매·유통 사실을 분리. 행위의 AND/OR가 사람 의견에서 확정되지 않은 부분은 UNRESOLVED 유지. 제품/행위의 실행 predicate는 후속 요구사항.'),
'N01-C06-A01':('FIELD|LOGIC|TRACK|OTHER','제품 원산지/제조사와 유통·판매 행위의 결합','기존 EXCLUSION 및 AND/OR로 구조 표현 가능; 제품-기업 관계 실행값 미정','원자 조건 분할 및 논리 구조 연결로 해결 가능','(외산품 관련 OR 대기업제품 관련)과 유통/판매의 대상 관계를 분리. 다른 제품을 취급한다는 사실까지 제외하지 않도록 범위를 명시. 두 제품 유형의 OR는 검수 의견 근거로 보존.'),
'N04-C02-A01':('FIELD|LOGIC|TRACK|EXCEPTION|OTHER','상담과 비상장 주식가치평가 자문의 서로 다른 트랙','BUSINESS_TYPE/정성 field와 논리로 초안 가능; 상장상태 실행 predicate 지원 미확인','기존 스키마 내 표현 가능; 원자 조건 분할 및 논리 구조 연결로 해결 가능','공통 (승계진행 OR 승계희망) AND 중소기업을 재사용하고 비상장 요건은 자문 트랙에만 적용. 상장 기업의 일반상담을 NOT_ELIGIBLE로 만들지 않음.'),
'N05-C03-A01':('FIELD|LOGIC|TRACK|EXCEPTION|EXTERNAL|OTHER','인증 신규/갱신/변경과 무관한 사후관리 검사','NOT/AND 및 검사대상 정성 field로 표현 가능; 인증 목적/행정처분은 별도 범위','원자 조건 분할 및 논리 구조 연결로 해결 가능; 추가 원문 근거 확보 필요','추가된 att_exclusion 문맥에는 해당 문장이 있어 기존 짧은 PRIMARY 인용을 대체할 정확 span을 사람이 확정. 사후관리 목적 AND NOT(신규/갱신/변경 관련)으로 범위를 검수. 법령 행정처분을 근거 없이 합치지 않음.'),
'N06-C01-A01':('FIELD|LOGIC|TRACK|EXCEPTION|OTHER','대체인력 채용 수요와 휴가/휴직 사유','기존 정성 field와 AND/OR 지원; 채용수요 원시 사실은 미확인','원자 조건 분할 및 논리 구조 연결로 해결 가능','(출산휴가 OR 육아휴직 OR 육아기 근로시간단축) AND 대체인력채용필요. 기타 사유는 열린 목록으로 미확정. 다른 대상 트랙에 필수 AND로 합치지 않음.'),
'N06-C02-A01':('FIELD|LOGIC|TRACK|TIME|OTHER','일시 공백과 단기/기간제 채용 수요','HIRE_STATUS/정성 field+AND/OR로 저장 가능; 단기의 정량 기간 미정','원자 조건 분할 및 논리 구조 연결로 해결 가능','일시적 인력공백 AND (단기채용필요 OR 기간제채용필요), 독립 대상 분기. 단기에 개월 수를 생성하지 않음.'),
'N06-C03-A01':('FIELD|LOGIC|TRACK|EXCEPTION|OTHER','채용희망·채용곤란·기업 규모와 열린 유형','BUSINESS_TYPE/HIRE_STATUS/정성 field와 논리 조합 가능','기존 스키마 내 표현 가능; 원자 조건 분할 및 논리 구조 연결로 해결 가능','채용희망 AND 적합인재채용곤란 AND (중소 OR 중견 OR 기타미확정). 열린 기타유형을 제외로 단정하지 않고 다른 대상 트랙과 독립 연결.'),
'N11-C02-A01':('FIELD|LOGIC|TRACK|EXCEPTION|EXTERNAL|OTHER','연구소/전담부서 인정기관 및 창업트랙 미적용','기존 CERTIFICATION과 OR/AND 및 scope는 표현 가능. EXISTS의 인증명은 Gold에서는 허용되나 운영 condition에는 충돌','기존 필드 활용 방식 개선 필요; 원자 조건 분할 및 논리 구조 연결로 해결 가능','(기업부설연구소 OR 연구개발전담부서) AND 한국산업기술진흥협회인정. 두 대상별 인정 사실과 문서 ID를 보존. 연구소 트랙에는 창업 업력 제한을 붙이지 않음. 법적 근거는 확보된 범위만 사용.'),
'N11-C02-A02':('FIELD|LOGIC|TRACK|EXCEPTION|EXTERNAL|OTHER','전담부서 인정과 연구소 대안, 발급기관','기존 CERTIFICATION/scope 및 논리 사용 가능; issuer/recognition을 판정할 실행계약 미확정','기존 필드 활용 방식 개선 필요; 추가 원문 근거 확보 필요','전담부서 인정과 발급기관을 묶되 N11-C02-A01의 OR 분기와 중복 leaf가 생기지 않도록 공통 인정사실을 참조. 창업기업 트랙과 독립 적용.'),
'N14-C04-A01':('FIELD|LOGIC|TRACK|EXTERNAL|OTHER','공공기관 종류·법정설립·단지입주자격','APPLICANT_TYPE/정성 field와 AND/OR 지원; 법령/관리기본계획의 실제 기준 미확보','원자 조건 분할 및 논리 구조 연결로 해결 가능; 추가 원문 근거 확보 필요; 보류 유지 필요','(공기업 OR 준정부기관) AND 관계법령설립 AND 관리계획입주자격으로 지원기관 트랙만 연결. 세부 기준 확보 전 true/false를 부여하지 않음.'),
'N20-C03-A01':('FIELD|LOGIC|TRACK|EXCEPTION|EXTERNAL|OTHER','제품/기술의 환경 관련성 및 기후분류와 결합','정성 조건/INDUSTRY/AND/OR로 원문 저장 가능; 환경영향 증명과 미정 기준은 실행 불가','원자 조건 분할 및 논리 구조 연결로 해결 가능; 기존 필드 활용 방식 개선 필요','에너지절감 OR 온실가스저감 OR 기타환경관련성. 기획/개발/판매 중 제품 또는 기술에 한정하고 기후38분류와 AND. 기타 관련성 및 정량 기준은 미확정; 없는 감축량 생성 금지.'),
'N02-C04-A01':('FIELD|LOGIC|TRACK|EXCEPTION|OTHER','공장등록과 면적/대장용도의 대체 요건','기존 CERTIFICATION/정성 수치/OR/AND로 구조 가능. 제조시설 면적 quantity basis 및 관련 서류 연결은 실행계약 검토','기존 스키마 내 표현 가능; 원자 조건 분할 및 논리 구조 연결로 해결 가능','공장등록 OR (제조시설면적 LT500m² AND 대장용도 IN[공장,제조업소]). 제조업은 별도 AND 유지. 기존 N02-C05의 leaf를 재사용하고 등록기업에 면적요건을 중복 AND하지 않음. N02 HOLD 유지.'),
'N02-C06-A01':('FIELD|LOGIC|TRACK|EXCEPTION|TIME|EXTERNAL|OTHER','동일/유사 건의 중복수혜와 기간 미정','PARTICIPATION_HISTORY/AND/OR 지원; 유사성 기준·사업관계·기간 미확정','원자 조건 분할 및 논리 구조 연결로 해결 가능; 추가 원문 근거 확보 필요; 보류 유지 필요','(동일건 OR 유사건) AND 중복수혜. 관련 없는 사업은 제외하지 않음. 유사성·중복기간은 원문 확보 전 미확정; N02 HOLD 유지.'),
}
# Specific assessment for all 42 normalized source conditions, not keyword-only approval.
FINDINGS={
'N09-C02-A01':'LTE7/YEAR와 창업기업 scope, RULE/보증접수일 설명 보존. 정확 날짜는 미확정. Gold RULE만으로 보증접수일 사건이 기계화되지는 않음.',
'N09-C03-A01':'보유/유효기간 AND 분할은 보존. 두 leaf scope가 기업으로 남아 벤처기업 트랙은 사람 사유에만 있음. 유효성 leaf는 null이며 운영 EXISTS 값 충돌도 남음.',
'N16-C02-A02':'지사/부설연구소라는 scope로 제한은 보존. BUSINESS_TYPE=대기업만 실행하면 본체기업을 허용할 위험; 역할 predicate/트랙은 미완성.',
'N01-C03-A01':'현재 등급과 과거 이력의 구분은 scope에 보존. 현 방송제한=미충족 및 과거이력 비제외는 실행가능한 predicate로 아직 표현되지 않음.',
'N01-C04-A01':'PREFERENCE와 신청 필수조건 아님을 보존. 현재자료에서 ELIGIBILITY로 뒤집은 흔적 없음; 판정 경로의 우대 비필수 처리 검증은 별개.',
'N01-C05-A01':'대기업/중견 프랜차이즈 IN 목록 보존. 기업규모와 프랜차이즈 관계를 하나의 BUSINESS_TYPE 값으로 합친 실행 의미는 미확정; 기타프랜차이즈 비제외는 사유에 보존.',
'N01-C07-A01':'4개 제외사유 OR 분할 보존. Gold leaf가 동일 null 정성조건이라 차별화된 원자 의미가 실제 Gold 필드에 없음. 불공정/기타 범위 미확정은 유지.',
'N01-C08-A01':'금융규제/국세/지방세 OR 분할 보존. 현재상태 기준은 사람 사유에만 있고 Gold에서는 독립 predicate/현재시점이 기계화되지 않음.',
'N03-C01-A02':'GTE3/MONTH와 동구 영업기간 scope 보존. field=BUSINESS_AGE가 남아 일반 업력으로 평가될 위험. scope 문구만으로 측정 basis 충돌이 해소되지 않음.',
'N03-C02-A01':'NICE710/GTE/POINT 보존. KCB와 OR는 사유에만 존재하고 정규화 결과에 교차 조건 edge가 없음.',
'N03-C02-A02':'KCB620/GTE/POINT 보존. NICE와 OR는 사유에만 존재하고 별도 조건간 연결 필요.',
'N03-C03-A01':'최근3개월/이력/제외 scope 보존. 기준일과 이력 시작/종료 사건을 기계화하지 않아 실행 불가.',
'N03-C04-A01':'당해연도/중앙 또는 지방/이전년도 비제외를 scope에 보존. 기준연도 및 OR leaf 연결은 미완성.',
'N05-C01-A01':'신청일 유효인증의 scope와 RULE 텍스트 보존. EXISTS GAP만으로 현재유효성 판정 불가; 인증 종류/보유/유효기간 분리가 필요.',
'N05-C02-A01':'UNCLASSIFIED 및 관할결정 scope로 변환. 지역거주 제한을 생성하지 않음. 정규화 이후 비자격 정책을 자격분모에 넣을지 검수 필요.',
'N07-C02-A01':'LT50000000/USD 및 전년도 총수출액 scope 일치. field는 QUALITATIVE이고 총수출액 측정종류·연도 및 지역/규모와 AND는 typed 계약 없음.',
'N07-C03-A01':'GT30000000/USD, 단체보험·직수출액·기간선택 미확정 보존. 전년도/최근1년 기준을 고정하지 않음. 정량 속성 및 트랙 연결은 미완성.',
'N10-C01-A01':'APPLICANT_TYPE IN의3개 목록 및 개인포상 scope 보존. 세부 자격은 미확정이며 IN을 만족했다고 전체 포상자격 확정 불가.',
'N10-C02-A01':'단체3종 IN과 지원우수단체 AND 문구/문맥 확대 보존. 지원우수단체 독립 leaf/AND는 생성되지 않아 구조상 부분반영.',
'N11-C01-A02':'중소기업/창업트랙/모집공고일 RULE 보존. 원문 법정세부자격 및 미확정7년차 조건과 AND는 연결되지 않음.',
'N12-C01-A01':'혁신기술 OR 혁신서비스 분할·정성 미확정 유지. 두 Gold leaf는 동일 null 의미로 남음.',
'N12-C02-A01':'LTE7/YEAR 및 APPLICATION_END 보존. 후보에 마감일 실제 날짜는 미입력 유지; 혁신조건과 AND 교차 edge는 없음.',
'N13-C02-A01':'신청시 FUTURE_FEASIBILITY와 평가시점 APPLICATION을 구분. Gold의 계약+2개월은 있으나 입주확정 전제는 사유에만 있음. fulfillment_phase POST_MOVE_IN이 계약후 이행시한과 정확히 같은지는 확인 필요.',
'N13-C02-A02':'CONTRACT_SIGNING+2 MONTH/LTE 및 사후의무 보존. 입주확정/계약 전제의 기계 predicate 없음. 목적지는 원문/사유로만 전달되며 POST_MOVE_IN 해석 검수 필요.',
'N14-C03-A01':'6개 산업 범주는 sidecar partial proposal/CONTEXT에 보존. Gold value/operator를 null로 둬 E/P의 없는 세부코드를 생성하지 않음. 따라서 형식 통과라도 업종조건 실행 불가.',
'N15-C01-A03':'기존기업 트랙/법률·붙임/업력AND scope 보존. 법정 1인창조기업 범위는 미확정이며 참조 외부조건 및 교차AND가 완성되지 않음.',
'N17-C01-A01':'해당여부 AND 통지서보유 분할 보존. 해당여부 leaf는 null로 미확정. 부적합 판정의 실행 연결은 없음; 유효기간을 새로 만들지는 않음.',
'N17-C04-A01':'신청시 이전가능성과 미래실제이행을 분리한 kind/평가시점 보존. 협약일을 CONTRACT_SIGNING으로 인코딩했는데 일반계약과 동일 사건인지 검수 필요; 역할·택1·목적지는 원문/사유에 남음.',
'N17-C04-A02':'30 DAY/LTE 사후이행을 보존. 협약을 CONTRACT_SIGNING으로 표현한 사건 alias 확인 필요; 기타사업장/미이행 제재는 확정하지 않음.',
'N18-C02-A01':'한국내 설립희망 OR 시장진출희망 분할 보존. 공통트랙 적용/현재 완료 비요구는 사유에만 있고 두 Gold leaf는 같은 null 정성조건.',
'N18-C03-A01':'해외 주활동지 해석/국적 제한 금지/예비 적용 미확정 보존. 사용자 해석을 해외활동 사실로 바꾸지 않았지만 APPLICANT_TYPE의 실제 실행 predicate는 없음.',
'N19-C02-A02':'제품 OR 서비스 출시준비 분할 보존. 예비창업자와 AND/출시완료 비요구는 사유만 보존. Gold 두 leaf는 같은 null 정성조건.',
'N19-C03-A01':'홍보소재4종 OR 분할과 원문확대 보존. 공통필수 미확정 유지. Gold4개는 같은 null 정성조건으로 종류를 구분할 수 없음.',
'N19-C04-A01':'지원신청 콘텐츠 scope로 기업자체와 구분. 권리침해 OR 명예훼손이 leaf/논리로 분리되지는 않았고 재제출 여부도 미확정.',
'N19-C05-A01':'콘텐츠 제외 scope는 보존. 불법/사행/성인/정치종교/투자보장 OR 목록은 사람 사유/원문에만 있고 structured leaf는 미생성.',
'N02-C01-A01':'신청일RULE/유효보험/대상사업장 scope 보존. 보장AND·OR는 의도적으로 미확정. 가입/유효성 predicate는 null 상태로 강제완성하지 않음.',
'N02-C03-A01':'중소기업EQ와 법정자격/다른조건AND scope 보존. 법정상세 미확정 및 N02 HOLD를 해제하지 않음.',
'N02-C05-A01':'LT500/m² 및 등록예외 분기 scope 보존. 등록증 보유시 면적 미적용이 구조상 NOT/선택분기로 연결되지 않아 독립 필수AND 해석 위험.',
'N02-C05-A02':'용도IN[공장,제조업소]와 면적AND/등록시미적용 scope 보존. 예외 AST 연결 없음; PRIMARY 인용은 짧고 확대 CONTEXT에서 제조업소를 확인해야 함.',
'N02-C07-A01':'휴업/폐업/국세/지방세 OR4분할 보존. 현재상태 기준이 사유에만 있고 Gold leaf는 서로 같은 null 정성조건. N02 HOLD 유지.',
'N08-C01-A01':'중소기업EQ/법제2조/지역AND scope 보존. 법정세부는 미확정이며 N08 HOLD 유지.',
'N08-C04-A01':'국세 OR 지방세2분할 보존. 현재상태/과거이력 비제외는 사유에만 존재하고 두 Gold leaf는 같은 null 의미. N08 HOLD 유지.',
}

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    protected={p:sha(p) for p in P.iterdir() if p.is_file()}
    for d in [V2,V3,ROOT/'schemas/conditions',ROOT/'data/goldsets/conditions/v1.1/20261126/final30/development']:
        protected.update({p:sha(p) for p in d.iterdir() if p.is_file()})
    protected[BOOK]=sha(BOOK);base=ROOT/'data/eval/gold30_extraction_baseline_20261128.json';protected[base]=sha(base)
    inherited=json.loads((P/'candidate_manifest.json').read_text(encoding='utf-8'))
    for name,expected in inherited['source_hashes'].items():
        path=ROOT/name;assert sha(path)==expected,name;protected[path]=expected
    protected[P/'.build/normalize.py']=sha(P/'.build/normalize.py')
    for name in ['evaluate_condition_pipeline.py','evaluate_condition_pipeline_v11.py','evaluate_new_condition_extraction.py','extract_condition_candidates.py','new_evalset_schema_adapter.py']:
        path=ROOT/'tools'/name;protected[path]=sha(path)
    records=read(P/'normalization_review_candidates.jsonl');gold=read(P/'gold_condition_candidates.jsonl');vv=validators()
    blockers=[r for r in records if r['human_decision']=='수정' and any(any('NO_UNAMBIGUOUS' in u for u in c['unresolved']) for c in r['candidates'])]
    converted=[r for r in records if r['human_decision']=='수정' and r not in blockers]
    assert len(blockers)==13 and {r['original_atomic_condition_id'] for r in blockers}==set(ANALYSIS)
    assert len(converted)==42 and {r['original_atomic_condition_id'] for r in converted}==set(FINDINGS)
    workbook=openpyxl.load_workbook(BOOK,data_only=True);rr=list(workbook.worksheets[1].values)
    reviews={r[1]:r for r in rr[7:] if r[1]}
    assert len(reviews)==103 and all(reviews[r['original_atomic_condition_id']][13]==r['human_reason'] for r in records)
    smap={s['청크 ID']:s['수집된 원문 그대로'] for s in read(V2/'input_sections.jsonl')}
    validation_rows=list(csv.DictReader((P/'schema_validation_results.csv').open(encoding='utf-8-sig')))
    failures=[r for r in validation_rows if r['gold_schema_pass']=='False'];assert len(failures)==1
    revalidated_errors=[dict(gold_condition_id=g['gold_condition_id'],errors=[e.message for e in vv['gold'].iter_errors(g)]) for g in gold]
    assert all(not r['errors'] for r in revalidated_errors)
    cause_names=dict(FIELD='기존 속성/필드 표현 한계',LOGIC='AND/OR/NOT 논리 관계',TRACK='트랙/적용 범위',EXCEPTION='예외/열린 목록',TIME='기준일/충족 시점',EXTERNAL='외부 법령/첨부 등 근거',OTHER='정규화 적용 범위/의미 판정 미완성')
    bs=[]
    for r in blockers:
        cid=r['original_atomic_condition_id'];codes,concept,capability,approach,plan=ANALYSIS[cid]
        # Review only; no operational record or schema modifications.
        if cid=='N01-C02-A01':concept='온라인 판매 가능 제품 및 제조·판매·유통 관계';capability='정성 field/논리로 원문 보존 가능; 제품·행위 predicate 미확정'
        cs=r['candidates'];bs.append(dict(original_atomic_condition_id=cid,source_condition_id=r['source_condition_id'],notice_id=r['notice_id'],cause_codes=codes,all_causes='; '.join(cause_names[x] for x in codes.split('|')),target_concept=concept,actual_blocker='NO_UNAMBIGUOUS_FIELD_PATCH; 기존 정규화기가 의견을 필드 패치로 확정하지 못함',schema_shape_status='Gold nodes all pass; not proof of executable semantics',existing_capability=capability,minimum_approach=approach,minimum_proposal=plan,human_reason=r['human_reason'],evidence_references=json.dumps([e for c in cs for e in (c['gold_candidate'] or {}).get('evidence_references',[])],ensure_ascii=False),schema_extension_decision='NOT_PROVEN_NECESSARY; optional typed predicate contract review',notice_hold=r['notice_hold'],review_status='UNREVIEWED'))
    csvout('normalization_blocker_analysis.csv',bs)
    align=[];duplicate_groups=[]
    for r in converted:
        cid=r['original_atomic_condition_id'];cs=r['candidates'];fingerprints=[]
        for c in cs:
            g=c['gold_candidate'];assert not list(vv['gold'].iter_errors(g))
            for ev in g['evidence_references']:
                assert smap[ev['document_id']][ev['start_char']:ev['end_char']]==ev['evidence_text']
            fingerprints.append(json.dumps({k:g.get(k) for k in ['condition_type','category','field','operator','value','value_type','unit','applicability_scope','reference_date','reference_date_type','fulfillment_phase','requirement_kind','temporal_constraint','raw_text','evidence_reference']},ensure_ascii=False,sort_keys=True))
        indistinct=len(cs)>1 and len(set(fingerprints))<len(fingerprints)
        if indistinct:duplicate_groups.append(cid)
        reason=r['human_reason'];split=next((c['split_relation'] for c in cs if c.get('split_relation')),None)
        conflict=cid=='N03-C01-A02'
        align.append(dict(original_atomic_condition_id=cid,notice_id=r['notice_id'],human_decision=r['human_decision'],human_reason=reason,reason_exactly_matches_completed_workbook=True,candidate_atomic_condition_ids='|'.join(c['candidate_atomic_condition_id'] for c in cs),gold_schema_valid=True,local_split_relation=split,split_predicates_distinguishable_in_gold=not indistinct,logic_and_scope_retention='Human reason/sidecar preserved; cross-condition executable logic not produced',assessment='STRUCTURED_FIELD_SEMANTIC_RISK' if conflict else 'STRUCTURED_PARTIAL_TEXT_PRESERVED',alignment_findings=FINDINGS[cid],additional_required_action='Resolve field measurement basis before any engine use' if conflict else 'Review missing typed predicates/track and exception links; do not treat shape success as semantic approval',source_evidence_roundtrip='PASS',notice_hold=r['notice_hold'],review_status='UNREVIEWED'))
    csvout('human_review_alignment_report.csv',align)
    fid=failures[0]['original_atomic_condition_id'];assert fid=='N17-C05-A01'
    failed_record=next(r for r in records if r['original_atomic_condition_id']==fid)
    assert failed_record['human_decision']=='보류' and all(c['gold_candidate'] is None for c in failed_record['candidates'])
    overlap={r['original_atomic_condition_id'] for r in blockers}&{fid}
    failreport=f'''# Gold 형식 미통과 1건 원인\n\n대상: **{fid}**, 공고 **{failed_record['notice_id']}**, 원본 조건 N17-C05. 사람 결정은 보류다.\n\n기록 필드: `evidence`\n\n기록 메시지: `{json.loads(failures[0]['errors'])[0]['message']}`\n\n이는 jsonschema validator가 존재하는 노드에 반환한 validation error가 아니라, 원래 Gold가 없어 후보 생성기가 작성한 보류 기록이다. gold_candidate=null이므로 JSON Schema 검사를 적용할 Gold 객체가 없다. 따라서 missing field를 빈 문자열로 채워 해결하는 단순 형식 오류가 아니다.\n\n고정 원문에는 제외목록 참조 문구만 있고 전체 제외 목록이 없다. 인용 공백 차이도 exact 실패 원인이었으나 공백만 정리해도 제외 범위/예외의 실질 근거 부족은 해결되지 않는다. 이전 단계에서 공식 포털 추가 목록의 존재는 확인했지만 현재 고정입력/검수완료 정답에 편입·확정되지 않았다. 사람 완료 엑셀도 추가자료 확인 전 보류를 명시한다. 이번에는 외부 원문을 추정하거나 기존 Gold를 수정하지 않았다.\n\n119개의 실제 Gold 후보를 기존 Gold v1.1 node 스키마로 재검사: **119/119 통과**. 120개 candidate 중 나머지1개는 **생성 보류/검사 불가**다. 기존 `gold_schema_pass=False`는 이 상태도 포함한 집계이므로 ‘잘못된 형식의 Gold 1개’로 해석하지 않는다.\n\n13건 정규화 미확정 집합과의 교집합: **{len(overlap)}건**. 두 문제는 별개이며 13건의13개 Gold node는 모두 형식 검증을 통과한다.\n\n최소 조치: 원문 판본/제외목록/예외 조항을 확보하고 문서 hash·좌표 및 사람 확인을 남긴 뒤 별도 후보를 생성한다. 그 전에는 보류 및 평가 분모 대응을 보존한다.\n'''
    (OUT/'gold_validation_failure_report.md').write_text(failreport,encoding='utf-8')
    proposal='''# 최소 스키마 및 표현 개선안 (진단 전용)

## 먼저 해결할 사항

13건에 공통인 직접 사유는 정규화기가 사람 사유를 확정된 필드 패치로 만들지 않은 것이다. 이 플래그는 스키마의 표현 불가능성 검사가 아니다. 13개 모두 Gold shape를 통과한다. 기존 Gold는 nullable value/operator, scope 문자열, 정성 field, source evidence, 기준일/시점/temporal_constraint를 지원하고 common logicalExpression은 AND/OR/NOT/UNRESOLVED 및 재귀 참조를 지원한다. 따라서 논리·트랙 의견이 아직 text에만 있다는 이유로 운영 스키마 확장을 선결 조건으로 삼지 않는다.

1. 명시된 목록의 분할과 기존 논리 연결을 우선 설계한다. 참조 가능한 기존 leaf를 재사용하고 새 후보 ID와 원본 ID 대응을 보존한다. AND/OR를 추정하거나 열린 기타 목록을 닫지 않는다.
2. 검수용 원문 predicate_text와 Gold value=null을 구분한다. 분리된 여러 Gold가 모두 동일한 field/value/scope/인용이라면 ID만 달라도 독립 원자 의미를 표현한 것이 아니다. predicate identity를 기존 field/value에 의미 손실 없이 옮길 수 없는 경우 미확정 유지한다.
3. scope 문자열의 본사·사업장·신청콘텐츠·대체인력 수요와 실제 profile/fact binding을 별도로 확인한다. scope가 있다는 이유만으로 엔진이 그 역할을 판정한다고 보지 않는다.
4. N02 공장등록 예외는 기존 OR(registration, AND(area<500, use in{factory,manufacturing facility}))로 설계 가능하다. 제조업을 별도 AND로 유지하며 등록 branch에는 면적조건을 적용하지 않는다. N04 비상장 자문/상장 일반상담과 N06 독립 지원유형 역시 먼저 기존 논리/트랙 연결로 해결한다.
5. N11 인증 종류와 발급기관/인정 사실을 분리하고 연구소트랙에 창업업력을 전파하지 않는다. Gold의 EXISTS+인증명은 허용되지만 운영 condition-v1.1은 EXISTS에서 value=null을 요구하므로 명칭을 삭제하는 변환은 금지한다. 기존 CERTIFICATION field/value의 적법한 판정 계약을 먼저 확인한다.

## 확장은 판정 요구사항 확정 후 선택

현재 확장이 필수라고 입증된 JSON 구조 결함은 없다. 다음은 기존 자유서술을 기계 판정으로 바꿀 때 검토할 **선택적 계약 확장 후보**이며 이번에는 추가하지 않는다.

|후보 개념|해당 사례|기존 구조로 가능한 부분|부족한 실행 의미 및 영향|
|---|---|---|---|
|대상 역할과 fact binding|제품/콘텐츠/공장/연구소/N18 주활동지|applicability_scope·정성 field|역할·사실 소유자·미입력 사실 처리. 선택적 context 버전에서만 정의하고 현재 추가필드 금지 스키마와 분리 필요|
|측정 basis/기간 사건|N03 동구 영업기간, N07 총/직수출, N02 면적|operator/value/unit와 source scope|일반 업력/매출액으로 잘못 평가하지 않도록 quantity_kind·기간사건의 실행 계약 검토. 필드 alias 확대로 의미를 섞으면 안 됨|
|인증 명칭/기관/결과/유효성|N05/N09/N11/N17|CERTIFICATION, evidence, reference_date|인증 종류와 유효상태/기간이 독립 사실인지 확인. 운영 EXISTS-null 충돌 처리 및 관련 profile unknown 정책 필요|
|트랙/예외 selector 및 미확정 precondition|N02/N04/N06/N14/N17|logicalExpression과 exception metadata|트랙을 branch로 표현하고 미확정 selector를 UNKNOWN으로 보존. 별도 조건/논리 adapter·검증·회귀 필요|
|제출 콘텐츠/제품 predicate 종류|N01/N19/N20|정성 field 및 원문|null 정성조건을 참/거짓으로 만드는 근거 기준이 필요. 환경·권리·제품 분류를 인증/산업코드에서 추론 금지|

운영 스키마에는 additionalProperties=false인 객체가 있으므로 임의 새 속성을 넣어 구버전 호환이라고 주장할 수 없다. 선택적 확장을 채택한다면 별도 명시 버전과 구버전 거부/원문보존 정책, 스키마·profile·adapter·evaluator 영향 분석 및 회귀가 필요하다. unknown을 false로 변환하는 fallback과 기존 strict baseline의 필드 치환은 금지한다. 지금 단계의 최소안은 기존 표현 활용 + 논리/범위 연결안 검수 + 부족한 원문 확보이며, 운영 코드/스키마 변경을 권한 없이 수행하지 않는다.

## 시점에 관한 후속 확인

N13 후보는 계약일+2개월 Gold temporal_constraint를 보존하지만 입주확정 precondition은 text뿐이고 fulfillment_phase=POST_MOVE_IN이 계약후 의무 기한과 같은지 미확정이다. N17은 협약일을 CONTRACT_SIGNING으로 매핑했으므로 두 용어의 사건 동일성을 확인해야 한다. raw_structured_candidate와 Gold에 temporal_constraint가 서로 다르게 반영된 점도 후속 단일화 후보이며 이번에 수정하지 않았다.
'''
    (OUT/'schema_minimal_extension_proposal.md').write_text(proposal,encoding='utf-8')
    assert all(sha(p)==h for p,h in protected.items())
    causes=Counter(c for r in bs for c in r['cause_codes'].split('|'))
    report=f'''# 정규화 후속 진단 결과\n\n- 구조화 불가로 집계된13건: **13/13 분석**. 원인은 복수 분류. 원래 플래그는 normalizer가 변경을 확정하지 못했다는 의미로, 실제 schema extension 필수 판정은 아니다.\n- 13건의13개 Gold shape는 모두 유효하다. 최소 개선은 원자화/기존 논리연결·scope/fact binding·근거 대조이며 외부 기준 미확보 항목은 계속 보류한다.\n- 실패1건은 N17-C05-A01의 Gold 생성 보류. 실제 존재119개 Gold의 schema 오류는0개. 13건과의 중복 **0건**.\n- 구조화/분할 후보42건: **42/42 사람 엑셀 사유와 대조**. 전부 사유 원문은 일치하지만 기계 의미 완전성과는 별개다. 구조 필드 위험1건(N03-C01-A02: 동구 영업기간을 BUSINESS_AGE에 저장), 나머지41건도 트랙/시점/정성 predicate가 text만 보존되거나 미확정인 부분이 있다. 전면 의미일치/실행 승인을 내리지 않았다.\n- 분할된 Gold의 핵심 필드/원문이 서로 구분되지 않는 원본군 **{len(duplicate_groups)}개**: {', '.join(duplicate_groups)}. OR/AND 라벨과 split_predicate_text는 검수 sidecar에 있지만 Gold의 null leaf만으로는 각 사실을 판정할 수 없다. 중복을 임의 삭제하지 않았다.\n- N13 입주확정 precondition과 POST_MOVE_IN 시점 의미, N17 협약일/CONTRACT_SIGNING 사건 대응, N09 벤처트랙 scope, N19 콘텐츠 범위 및 OR 미분리 등을 alignment CSV에 기록했다.\n\n원인별13건 집계(비배타): {dict(causes)}\n\n산출물은 진단5개 파일뿐이며 기존 후보/엑셀/스키마/Gold/고정원문/기준선 등 보호대상 **{len(protected)}개**의 해시는 전후 모두 일치했다. N02/N08 HOLD 및 공식승인 상태 유지. 성능 재평가·기존 데이터 수정 없음. 각 출력의 review_status는 UNREVIEWED이며 이번 진단도 독립 사람 검수 승인이 아니다.\n'''
    (OUT/'normalization_followup_report.md').write_text(report,encoding='utf-8')
    print(json.dumps(dict(blockers=len(bs),alignment=len(align),gold_available=len(gold),gold_actual_schema_errors=0,missing_gold=fid,intersection=len(overlap),split_indistinct_groups=duplicate_groups,protected_unchanged=len(protected)),ensure_ascii=False))
if __name__=='__main__':main()
