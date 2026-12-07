"""Read-only full-schema and blocker audit; append only three review artifacts."""
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
import jsonschema
from referencing import Registry, Resource
ROOT=Path(__file__).resolve().parents[1]
D=ROOT/'data/eval/new_three_value_review_v3_20261207'
V2=ROOT/'data/eval/new_three_value_review_v2_20261207'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()]
def csvout(name,rows):
    with (D/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def main():
    output_names={'new_evalset_blocker_triage.csv','new_evalset_notice_readiness.csv','new_evalset_schema_gap_report.md'}
    protected={p:sha(p) for p in D.iterdir() if p.name not in output_names}
    raw=list(csv.DictReader((D/'new_evalset_semantic_review_issues.csv').open(encoding='utf-8-sig')))
    unique={}
    for i,r in enumerate(raw,2):
        key=(r['record_id'],r['code'],r['note']);unique.setdefault(key,dict(row=r,source_rows=[]))['source_rows'].append(i)
    atoms=read(D/'new_evalset_atomic_conditions_draft.jsonl'); trees=read(D/'new_evalset_logic_draft.jsonl')
    profiles=read(D/'new_evalset_profiles_typed_draft.jsonl');verdicts=read(D/'new_evalset_verdict_review_proposals.jsonl')
    sources=read(V2/'input_sections.jsonl')
    resources=[];schemas={}
    for p in (ROOT/'schemas/conditions').glob('*.schema.json'):
        s=json.loads(p.read_text(encoding='utf-8'));schemas[p.name]=s
        if '$id' in s: resources.append((s['$id'],Resource.from_contents(s)))
    registry=Registry().with_resources(resources)
    def validate(rows,schema):
        validator=jsonschema.Draft202012Validator(schema,registry=registry)
        return [list(validator.iter_errors(r)) for r in rows]
    ae=validate(atoms,schemas['condition-v1.1.schema.json'])
    gold=schemas['condition-gold-review-v1.1.schema.json']
    ge=validate(atoms,{'$ref':gold['$id']+'#/$defs/goldCondition'})
    common=schemas['condition-common-v1.1.schema.json']
    te=validate(trees,{'$ref':common['$id']+'#/$defs/logicalExpression'})
    supported={'N01-C05','N01-C07','N01-C08','N02-C06','N02-C07','N03-C03','N03-C04','N04-C02','N08-C04','N09-C05','N10-C01','N10-C02'}
    external={'N03-C05','N05-C03','N08-C03','N11-C03','N15-C02','N17-C05','N20-C02'}
    triage=[]
    for data in unique.values():
        r=data['row']; cid=r['record_id']; code=r['code']; cls='NOT_APPLICABLE'
        if code=='SEMANTIC_MAPPING_UNRESOLVED':
            cls='EXISTING_SCHEMA_SUPPORTED' if cid in supported else 'EXTERNAL_EVIDENCE_REQUIRED' if cid in external else 'QUALITATIVE_REVIEW_REQUIRED'
        action={'EXISTING_SCHEMA_SUPPORTED':'기존 field/논리/인증·이력 모델로 의미 매핑 검수; 현재 draft의 직접 호환을 뜻하지 않음','EXTERNAL_EVIDENCE_REQUIRED':'외부 목록/원문 전체/조항 확보 후 범위 검수','QUALITATIVE_REVIEW_REQUIRED':'정성 요건 원문과 적용 대상 검수; 불리언/정량값 생성 금지'}.get(cls,'원래 이슈와 적용 범위 검수')
        triage.append(dict(record_id=cid,issue_code=code,source_csv_rows='|'.join(map(str,data['source_rows'])),original_occurrences=len(data['source_rows']),semantic_class=cls,technical_blocker=code in {'NEEDS_EVIDENCE','NEEDS_LOGIC_REVIEW','SEMANTIC_MAPPING_UNRESOLVED'},human_review_required=True,current_evaluation_disposition='HOLD' if cid.startswith(('N02','N08','P08')) else 'BLOCKED_PENDING_REVIEW',reason=r['note'],minimum_next_action=action,review_status='UNREVIEWED'))
    # Full-schema incompatibilities and missing issue-level traceability are explicit new audit findings.
    for cid,code,note in [('ALL-ATOMS','FULL_SCHEMA_INCOMPATIBLE',f'{sum(bool(e) for e in ae)}/103 condition-v1.1; {sum(bool(e) for e in ge)}/103 Gold node validation failures'),('ALL-AST','FULL_SCHEMA_INCOMPATIBLE',f'{sum(bool(e) for e in te)}/{len(trees)} logicalExpression validation failures')]:
        triage.append(dict(record_id=cid,issue_code=code,source_csv_rows='',original_occurrences=0,semantic_class='NOT_APPLICABLE',technical_blocker=True,human_review_required=True,current_evaluation_disposition='BLOCKED',reason=note,minimum_next_action='검수 envelope를 운영 입력으로 바꾸는 별도 명시적 adapter 필요; 스키마 확장과 구분',review_status='UNREVIEWED'))
    for case in ['N06','N07','N14','N19']:
        root=next(t for t in trees if t['logic_id']==case+'-ROOT')
        triage.append(dict(record_id=case+'-ROOT',issue_code='NOTICE_LOGIC_UNRESOLVED_TRACE',source_csv_rows='',original_occurrences=0,semantic_class='NOT_APPLICABLE',technical_blocker=True,human_review_required=True,current_evaluation_disposition='BLOCKED',reason=f"AST operator={root['operator']}; 원래 issue CSV에는 공고 root 행이 없음",minimum_next_action='트랙과 제외/우대/미래 이행 적용 범위 독립 검수',review_status='UNREVIEWED'))
    readiness=[]
    for case in [f'N{i:02}' for i in range(1,21)]:
        aa=[(a,ae[i]) for i,a in enumerate(atoms) if a['source_condition_id'].startswith(case)]
        tt=[t for t in trees if t['logic_id'].startswith(case)]
        pp=[p for p in profiles if p['profile_id'].startswith('P'+case[1:])]
        vv=[v for v in verdicts if v['judgment_id'].startswith(case)]
        missing=[a['atomic_condition_id'] for a,e in aa if not a['evidence']]
        unresolved=[t['logic_id'] for t in tt if t['operator']=='UNRESOLVED']
        readiness.append(dict(case_id=case,notice_id=aa[0][0]['notice_id'],atomic_conditions=len(aa),operational_condition_schema='FAIL_DIRECT_INPUT',evidence_status='MISSING:'+ '|'.join(missing) if missing else 'EXACT_SECTION_EVIDENCE_AVAILABLE; atom-specific scope UNREVIEWED',logic_complete=False,unresolved_logic_ids='|'.join(unresolved),profile_status=f'{len(pp)} mapped envelopes; typed field semantics/unsupported facts require review',expected_verdict_review=f'{len(vv)} UNREVIEWED',input_completeness='PROVIDED_SECTIONS_ONLY; full notice/attachments NOT_CERTIFIED',data_leakage_risk='HOLD_POSSIBLE' if case in {'N02','N08'} else 'ID_NONOVERLAP_ONLY; semantic independence unapproved',extraction_evaluation='BLOCKED; partial evidence audit only',three_value_evaluation='BLOCKED',official_evaluation_approved=False,technical_blockers='full schema adapter; unresolved semantic fields; AST contract/track scope'+('; missing exact evidence' if missing else ''),human_review_required='atomic boundaries; operator/value/unit; track/exception; profile role/address; expected label and full source coverage',review_status='UNREVIEWED'))
    # Validate the engine's three-valued primitives only; no eligibility scoring.
    sys.path.insert(0,str(ROOT/'tools'))
    from graphrag.evaluator import combine
    checks=[('AND',['UNSATISFIED','UNKNOWN'],'UNSATISFIED'),('AND',['SATISFIED','UNKNOWN'],'UNKNOWN'),('AND',['SATISFIED','SATISFIED'],'SATISFIED'),('OR',['SATISFIED','UNKNOWN'],'SATISFIED'),('OR',['UNSATISFIED','UNSATISFIED'],'UNSATISFIED'),('OR',['UNSATISFIED','UNKNOWN'],'UNKNOWN'),('UNRESOLVED',['SATISFIED'],'UNKNOWN')]
    assert all(combine(op,kids)==want for op,kids,want in checks)
    csvout('new_evalset_blocker_triage.csv',triage);csvout('new_evalset_notice_readiness.csv',readiness)
    counts=Counter(r['semantic_class'] for r in triage if r['issue_code']=='SEMANTIC_MAPPING_UNRESOLVED')
    report=f'''# v3 평가 차단 이슈 최종 분류\n\n## 이슈 정합성\n\n원본 {len(raw)}행 / 고유 대상 {len({r['record_id'] for r in raw})}개. 완전 동일 행 제거 후 {len(unique)}행. N17-C04 QUOTE_SCOPE_CORRECTION 2행은 원문 scope 수정이 두 atom 생성 중 반복 기록된 것으로, triage에서는 1행과 원본 CSV 행 번호를 보존했다. 원본 이슈는 수정하지 않았다. 신규 기술/추적 진단 6행을 추가하여 triage는 {len(triage)}행이다.\n\n보고서는 N06/N07/N14/N19 트랙 미해결을 적었지만 issue CSV는 이 공고 root를 명시하지 않았다. AST에는 네 공고 모두 UNRESOLVED root가 있어 완전한 추적 누락은 아니며, triage에 root별 차단 행을 추가했다. 전체 공고 root 20개가 UNRESOLVED이므로 일부 local OR/AND가 있어도 공고 판정 논리는 실행 승인 불가다.\n\n## 의미 매핑 32건\n\n{dict(counts)}. SCHEMA_EXTENSION_REQUIRED 확정은 0건. 현 구조가 열린 field/value/scope와 정성 원문을 허용하므로 미매핑을 곧바로 스키마 표현 불가로 간주하지 않았다. 기존 스키마 표현 가능은 adapter 구현·실행 의미 지원 완료를 뜻하지 않는다. 정성 판정 기준은 사람 검수로 남겼고, 외부 증거가 필요한 조항은 별도 분류했다. N09-C05는 일반 정책으로 저장 가능하나 자격 판정의 필수 leaf가 아니므로 의미 미해결 집계에는 원래 이슈로만 남긴다. 스키마 확장 필요성은 보험 보장 내용, 다중 사업장 전칭, track-specific 수출액/시점 등 실행 요구를 구체화한 뒤 결정한다.\n\n## 운영 스키마 전체 검증\n\nDraft 2020-12와 로컬 schema registry로 refs까지 해석하여 전체 레코드를 직접 검증했다. 필드 projection 통과와 구분한다.\n\n- condition-v1.1: {sum(not e for e in ae)}/{len(atoms)} 통과\n- condition-gold-review-v1.1의 goldCondition 전체 node: {sum(not e for e in ge)}/{len(atoms)} 통과\n- common-v1.1 logicalExpression 전체 AST node: {sum(not e for e in te)}/{len(trees)} 통과\n\nreview envelope의 atomic_condition_id/source_condition_id/evidence와 운영 condition_id/schema_version/source/value_type/unit 등의 계약이 다르다. Gold node는 GOLD ID 형식, source completeness, decision_possible, temporal constraint 등 필수 필드가 없다. AST는 logic_id/logic_ref를 쓰며 운영은 node_type/group_id/condition_id와 재귀 children/evidence를 요구한다. 이 상태로 평가기에 전달하면 정상적인 UNKNOWN 전파 이전에 입력/키 오류가 날 수 있다. 기술 차단은 우선 adapter/데이터 계약 변환이며 운영 스키마 수정이 자동으로 필요한 것은 아니다.\n\n원본 오류 예시(레코드별 전체 검증 결과를 재현 가능):\n'''
    for label,errs in [('condition',ae),('gold',ge),('AST',te)]:
        report+=f'\n### {label}\n\n'
        report+='\n'.join('- '+e.message[:650] for e in errs[0][:5])+'\n'
    report+='''\n## 논리·3값 전파\n\n기존 combine()에 AND/OR/UNRESOLVED의 7개 기본 진리표 사례를 적용해 기대값을 확인했다. 이는 평가셋 실행/공식 점수가 아니다. AND의 명확한 미충족 우선, OR의 충족 우선, 나머지 UNKNOWN 전파는 가능하지만 v3 AST가 직접 입력 계약과 달라 실제 공고별 전파는 검증되지 않았다. 제외 사실의 true와 자격 충족 true는 의미가 반대이며, 우대 조건·미래 이행 leaf를 현재 필수 자격과 AND로 묶어서는 안 된다. N17 신산업 예외와 N20 기존기업/예비창업 주소 트랙 등의 selector가 실행 가능한 predicate로 완성되지 않아 generic OR만으로는 안전하게 판정할 수 없다.\n\n## 근거 확인\n\nN17-C05-A01의 원문은 ‘신청 제외 대상’ 뒤 공백이 2개이며 source_quote는 1개라 exact가 실패했다. 공백 정규화로 유사 문자열 위치를 찾을 수 있지만 원본 atom은 변경하지 않았다. 더 중요한 한계는 참조한 신청 제외 대상 전체 목록이 고정 구역에 없다는 것이다. 문장 존재의 제한된 evidence 감사만 가능하며 제외 여부 평가는 불가하다.\n\nN17-C04 수정 인용은 고정 원문 3)항의 한 줄 전체와 정확히 일치하며 ‘본점/지점/연구소 등 택1’을 보존한다. 현재 일반 주소를 그 역할로 추론하지 않는 점과 이전 가능성/실제 미래 이행을 구분한 점은 유지해야 한다. 동일 인용을 두 atom이 공유해도 신청 당시 가능성 판단과 협약 후 30일 이행 완료 판정이 같은 사실은 아니다. 미래 의무의 평가 시점과 temporal_constraint는 추가 검수/계약 변환 필요다.\n\n## 최소 선행 작업\n\n1. 독립 검수자가 74조건 원자화·정성/외부 증거·트랙 예외를 확정하고 60프로필/60기대값을 검수한다. N02/N08 HOLD 해제 근거가 있어야 한다.\n2. 고정 section text hash와 좌표를 유지하는 운영 Gold/condition/AST adapter를 별도 구현하고 전체 스키마를 통과시킨다. 임의 값 채우기나 전부 AND 결합은 금지한다.\n3. 각 atom의 field/operator/value/unit, 적용 대상·시점 및 profile attribute 지원을 확인하고, 미지원 의미는 UNKNOWN으로 남기는 경로를 실제 엔진에서 별도 검증한다.\n4. 추출 평가는 범위가 검수된 원문/Gold만, 판정 평가는 완결된 트랙·제외·프로필·기대값을 대상으로 준비한다. 지금은 20공고 모두 공식 평가 미승인이다.\n\n모든 관리 상태 UNREVIEWED. 운영 코드/스키마/기존 v3/Gold/입력 테스트/기준선은 보존했고 점수를 산출하지 않았다.\n'''
    assert all(sha(p)==h for p,h in protected.items())
    m=json.loads((V2/'new_evalset_snapshot_manifest.json').read_text(encoding='utf-8'))
    snapshot_ok=all(sha(V2/name)==r['sha256'] for name,r in m['files'].items())
    report+=f'\n기존 v3 파일 hash 보존: {True}. v2 manifest 파일 hash 일치: {snapshot_ok}.\n'
    (D/'new_evalset_schema_gap_report.md').write_text(report,encoding='utf-8')
    print(json.dumps(dict(original_rows=len(raw),unique_targets=len({r['record_id'] for r in raw}),deduplicated=len(unique),triage_rows=len(triage),semantic_classes=counts,condition_pass=sum(not e for e in ae),gold_pass=sum(not e for e in ge),ast_pass=sum(not e for e in te),ast_nodes=len(trees),snapshot_ok=snapshot_ok),ensure_ascii=False))
if __name__=='__main__':main()
