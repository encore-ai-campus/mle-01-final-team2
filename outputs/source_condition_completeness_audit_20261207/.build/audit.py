"""Read-only, manually annotated source audit. Not an extraction rule or evaluator."""
import csv, hashlib, json, sys
from pathlib import Path
from collections import Counter, defaultdict

ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent.parent
BUILD=OUT/'.build'
SOURCE=ROOT/'data/eval/new_three_value_review_v2_20261207/input_sections.jsonl'
CHUNKS=SOURCE.with_name('input_chunks.jsonl')
V2=ROOT/'outputs/condition_gold_normalization_candidates_v2_20261207'
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):
    with p.open(encoding='utf-8-sig') as f:return [json.loads(line) for line in f if line.strip()]
def write(p,rows):p.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8')
def csvout(p,rows):
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in r.items()} for r in rows)
def frozen_inventory():
    # Stage 1 deliberately never opens conditions, normalization candidates, or extractor output.
    sections=read(SOURCE);chunks={c['chunk_id']:c for c in read(CHUNKS)}
    assert len(sections)==128 and len(chunks)==128
    rows=[];counter=Counter();errors=[]
    for a in csv.DictReader((BUILD/'source_annotations.tsv').open(encoding='utf-8'),delimiter='\t'):
        s=sections[int(a['section'])-1];text=s['수집된 원문 그대로'];anchor=a['anchor']
        pos=text.find(anchor)
        if pos<0:errors.append((a['section'],anchor));continue
        start=text.rfind('\n',0,pos)+1;end=text.find('\n',pos+len(anchor));end=len(text) if end<0 else end
        # Include following line when the original OCR sentence wraps; the full chunk stays available.
        if end<len(text) and not text[end+1:].startswith(('•','-','❍','□','※','○')):
            z=text.find('\n',end+1);end=len(text) if z<0 else z
        label=s['공고번호'];counter[label]+=1;cid=f'{label}-SRC-{counter[label]:03}'
        assert chunks[s['청크 ID']]['text']==text
        rows.append(dict(inventory_id=cid,notice_label=label,notice_id=s['청크 ID'].split('#')[0],source_section_number=int(a['section']),semantic_condition=a['meaning'],condition_role=a['role'],applicability_scope=a['scope'],expected_logic=a['logic'],evidence=[dict(chunk_id=s['청크 ID'],source_field=s['청크 ID']+':text',start=start,end=end,quote=text[start:end],coordinate_system='UNICODE_CODE_POINT_END_EXCLUSIVE',text_sha256=hashlib.sha256(text.encode()).hexdigest())],surrounding_context=text[max(0,start-160):min(len(text),end+200)],source_text=text,source_origin=s['출처 종류'],review_status='UNREVIEWED',review_provenance='AI_SOURCE_FIRST_AUDIT',official_gold=False))
    if errors:raise ValueError(errors)
    assert set(counter)=={f'N{i:02}' for i in range(1,21)}
    path=OUT/'source_condition_inventory.jsonl';write(path,rows)
    (BUILD/'inventory_freeze.json').write_text(json.dumps(dict(source_sha256=sha(SOURCE),chunks_sha256=sha(CHUNKS),inventory_sha256=sha(path),rows=len(rows),stage='Source annotations frozen before loading v2 candidates',annotation_sha256=sha(BUILD/'source_annotations.tsv')),indent=2),encoding='utf-8')
    print('source-first inventory frozen',len(rows),dict(counter))

def protect():
    baseline=json.loads((V2/'protected_hashes_and_validation.json').read_text(encoding='utf-8'))['protected']
    paths={str(Path(k)):v for k,v in baseline.items()}
    for p in V2.rglob('*'):
        if p.is_file():paths[str(p.relative_to(ROOT))]=sha(p)
    paths[str(SOURCE.relative_to(ROOT))]=sha(SOURCE);paths[str(CHUNKS.relative_to(ROOT))]=sha(CHUNKS)
    snapshot={k:sha(ROOT/k) for k in paths}
    assert all(snapshot[k]==v for k,v in baseline.items()),'Pre-existing protected baseline differs'
    p=BUILD/'protected_before.json'
    if p.exists():assert json.loads(p.read_text())==snapshot,'Protected inputs changed during audit'
    else:p.write_text(json.dumps(snapshot,indent=2),encoding='utf-8')
    return snapshot,len(baseline)

NONQUAL={'BENEFIT','BENEFIT_SCOPE','PREFERENCE','SELECTION','INFORMATION','POLICY','REMEDY_SCOPE'}
# These are review-only parameters explicitly visible in the frozen text, not engine facts.
PARAMETERS={
 'N01-SRC-021':{'start_date':'2026-04-22','end_date':'2026-12-18'},
 'N02-SRC-012':{'insured_object':'사업장(공장)','operator':'GTE','value':12,'unit':'MONTH'},
 'N02-SRC-014':{'payment_years':[2025,2026],'annualization':'만1년','minimum_duration':{'value':1,'unit':'YEAR'}},
 'N03-SRC-005':{'lookback':{'value':3,'unit':'MONTH'},'alternatives':[{'continuous_overdue_days_gte':30},{'continuous_overdue_days_gte':10,'occurrences_gte':4}]},
 'N07-SRC-005':{'transaction_types':['일반수출','위탁가공무역','중계무역'],'SME_settlement_lte':{'value':1,'unit':'YEAR'},'MID_settlement_lte':{'value':180,'unit':'DAY'}},
 'N09-SRC-004':{'origin':'수도권','destination':'비수도권','business_site':'주사업장','recent_period':{'value':3,'unit':'YEAR'},'business_type':'중소기업'},
 'N09-SRC-012':{'measured_quantity':'상시근로자수 증가율','comparison':'GTE','value':10,'unit':'PERCENT','basis':'직전연도','open_list':True},
 'N09-SRC-019':{'start_event':'추천서 발급일','comparison':'LTE','value':30,'unit':'DAY','exception':'말일 휴일이면 익영업일'},
 'N11-SRC-004':{'contract_payment_percent':20,'documents':'자격서류·계약서류 모두','phase':'CONTRACT'},
 'N14-SRC-006':{'reservation_deposit_percent':10,'basis':'보증금','phase':'APPLICATION'},
 'N14-SRC-007':{'start_event':'계약체결일','comparison':'LTE','value':3,'unit':'MONTH'},
 'N20-SRC-005':{'mandatory_center_visit_rounds':[1],'exception_rounds':[2,3],'exception_trigger':'불가피한 경우','exception_location':'멘티 기업'},
}

def audit():
    protected,basecount=protect()
    freeze=json.loads((BUILD/'inventory_freeze.json').read_text())
    initial=OUT/'source_condition_inventory.jsonl'
    if not (BUILD/'source_inventory_frozen.jsonl').exists():
        assert sha(initial)==freeze['inventory_sha256'];(BUILD/'source_inventory_frozen.jsonl').write_bytes(initial.read_bytes())
    assert sha(BUILD/'source_inventory_frozen.jsonl')==freeze['inventory_sha256']
    inventory=read(BUILD/'source_inventory_frozen.jsonl');sections=read(SOURCE)
    # Evidence-only correction: the short phrase also occurs in a previous sentence.
    tail=next(r for r in inventory if r['inventory_id']=='N19-SRC-010')
    t=tail['source_text'];e=tail['evidence'][0];e.update(start=t.rfind('\n기사 게재')+1,end=len(t),quote=t[t.rfind('\n기사 게재')+1:])
    tail['surrounding_context']=t[max(0,e['start']-160):];tail['evidence_correction']='마지막 독립 행 기사 게재의 위치로 한정. 의미 목록 변경 없음.'
    for r in inventory:
        e=r['evidence'][0]
        r['source_context_reference']={'chunk_id':e['chunk_id'],'start':0,'end':len(r['source_text']),'coordinate_system':e['coordinate_system']}
    write(initial,inventory)
    # Stage 2 starts only after frozen source-first semantic inventory has been committed above.
    v2=read(V2/'normalization_review_candidates_v2.jsonl');byorig={r['original_atomic_condition_id']:r for r in v2}
    atoms=read(ROOT/'data/eval/new_three_value_review_v3_20261207/new_evalset_atomic_conditions_draft.jsonl')
    original74=read(SOURCE.with_name('new_evalset_condition_review.jsonl'))
    assert len(original74)==74
    byatom={r['atomic_condition_id']:r for r in atoms}
    allc=[c for r in v2 for c in r['candidates']];bycid={c['candidate_atomic_condition_id']:c for c in allc}
    assert len(atoms)==len(v2)==len(byorig)==103 and len(allc)==len(bycid)==144
    assert sum(c.get('gold_candidate') is not None for c in allc)==143
    assert set(byatom)==set(byorig)
    assert Counter(r['human_decision'] for r in v2)=={'승인':38,'수정':55,'보류':10}
    assert next(r for r in v2 if r['original_atomic_condition_id']=='N17-C05-A01')['candidates'][0]['gold_candidate'] is None
    import openpyxl
    w=openpyxl.load_workbook(ROOT/'outputs/new_condition_extraction_human_review_completed.xlsx',read_only=True,data_only=True)
    nr=list(w['공고 검수'].values);meta={r[2]:{'title':r[4],'notice_id':r[3],'source':r[5],'source_scope':r[6]} for r in nr[7:] if r[2]}
    hr=list(w['조건 검수'].values);review={r[1]:r for r in hr[7:] if r[1]}
    assert len(meta)==20 and set(review)==set(byorig)
    for k,r in byorig.items():assert review[k][12]==r['human_decision'] and review[k][13]==r['human_reason']
    w.close()
    assessments={r['inventory_id']:r for r in csv.DictReader((BUILD/'coverage_annotations.tsv').open(encoding='utf-8'),delimiter='\t')}
    assert len(assessments)==len(inventory) and set(assessments)=={r['inventory_id'] for r in inventory}
    coverage=[];missing=[];partial=[];reverse=defaultdict(list)
    for r in inventory:
        a=assessments[r['inventory_id']];orig=[s for s in a['original_ids'].split(',') if s]
        assert set(orig)<=set(byorig) and all(k.startswith(r['notice_label']+'-') for k in orig)
        ids=[c['candidate_atomic_condition_id'] for k in orig for c in byorig[k]['candidates']]
        for cid in ids:reverse[cid].append(r['inventory_id'])
        phase='POST_SELECTION' if r['condition_role']=='FUTURE_OBLIGATION' else 'PROCEDURAL' if r['condition_role']=='PROCEDURAL' else 'QUALIFICATION' if r['condition_role'] not in NONQUAL else 'OUT_OF_SCOPE'
        candidates=[{'candidate_id':c,'gold_value':(bycid[c].get('gold_candidate') or {}).get('value'),'gold_scope':(bycid[c].get('gold_candidate') or {}).get('applicability_scope'),'gold_operator':(bycid[c].get('gold_candidate') or {}).get('operator'),'gold_field':(bycid[c].get('gold_candidate') or {}).get('field'),'human_decision':byorig[k]['human_decision'],'human_reason':byorig[k]['human_reason']} for k in orig for c in [x['candidate_atomic_condition_id'] for x in byorig[k]['candidates']]]
        sourceids=sorted({byorig[k]['source_condition_id'] for k in orig})
        if r['inventory_id']=='N09-SRC-025':sourceids=['N09-C05']
        row=dict(inventory_id=r['inventory_id'],notice_label=r['notice_label'],notice_id=r['notice_id'],semantic_condition=r['semantic_condition'],condition_role=r['condition_role'],audit_scope=phase,status=a['status'],original_source_condition_ids=sourceids,original_atomic_condition_ids=orig,v2_candidate_ids=ids,reason=a['reason'],evidence=r['evidence'],applicability_scope=r['applicability_scope'],expected_logic=r['expected_logic'],existing_values=candidates,human_review_status='UNREVIEWED',notice_hold=r['notice_label'] in {'N02','N08'},evaluation_denominator_changed=False)
        coverage.append(row)
        if a['status'] in {'MISSING','PARTIAL'}:
            e=r['evidence'][0]
            proposal=dict(candidate_id=r['inventory_id'].replace('-SRC-','-AUDIT-'),inventory_id=r['inventory_id'],notice_label=r['notice_label'],notice_id=r['notice_id'],coverage_status=a['status'],condition_role=r['condition_role'],audit_scope=phase,evidence_quote=e['quote'],surrounding_context=r['surrounding_context'],source_chunk_text=r['source_text'],evidence=r['evidence'],source_context_reference=r['source_context_reference'],condition_type_candidate='EXCLUSION' if r['condition_role']=='EXCLUSION' else 'ELIGIBILITY' if phase=='QUALIFICATION' else None,structured_value_candidate={'predicate_text':r['semantic_condition'],'explicit_parameters':PARAMETERS.get(r['inventory_id'],{}),'truth_value':None},operational_field=None,operational_schema_validated=False,applicability_scope_candidate=r['applicability_scope'],expected_logic_candidate=r['expected_logic'],logic_execution_approved=False,existing_atomic_ids=orig,existing_v2_candidate_ids=ids,existing_values=candidates,reason=a['reason'],additional_confirmation=['원문 의미·적용범위 독립 사람 확인',r['expected_logic'],'정량 파라미터 외 필수 필드/논리 확정 전 운영 Gold로 사용 금지'],human_review_status='UNREVIEWED',notice_hold=r['notice_label'] in {'N02','N08'},official_gold=False,approved_for_evaluation=False)
            (missing if a['status']=='MISSING' else partial).append(proposal)
    write(OUT/'missing_condition_candidates.jsonl',missing);write(OUT/'partial_condition_candidates.jsonl',partial)
    counts=Counter(r['status'] for r in coverage)
    # Duplicate predicates are diagnostic sidecars; don't double count a source obligation.
    duplicates=[dict(notice_label='N02',original_ids=['N02-C04-A01','N02-C05-A01','N02-C05-A02'],inventory_id='N02-SRC-005',status='DUPLICATE',reason='공장등록 예외 수식 안의 면적/용도와 별도 C05 조건이 겹침. 삭제·합산하지 않고 분기 참조 검수.'),dict(notice_label='N04',original_ids=['N04-C01-A01','N04-C01-A02','N04-C02-A01'],inventory_id='N04-SRC-001',status='DUPLICATE',reason='승계진행·희망·중소기업 공통 predicate 중복. 비상장 트랙별 요구사항과 분리 필요.'),dict(notice_label='N11',original_ids=['N11-C02-A01','N11-C02-A02'],inventory_id='N11-SRC-002',status='DUPLICATE',reason='연구개발전담부서·KOITA 인정이 C02-A01 분할과 C02-A02에 중복. 관계 보존 후 재사용 검수.')]
    dupby={d['inventory_id']:d for d in duplicates}
    for r in coverage:
        d=dupby.get(r['inventory_id']);r['secondary_relation_status']='DUPLICATE' if d else None;r['duplicate_original_ids']=d['original_ids'] if d else [];r['duplicate_reason']=d['reason'] if d else None
    csvout(OUT/'condition_coverage_review.csv',coverage)
    notices=[]
    for label in sorted(meta):
        cr=[r for r in coverage if r['notice_label']==label];c=Counter(r['status'] for r in cr);core=Counter(r['status'] for r in cr if r['audit_scope']=='QUALIFICATION')
        notices.append(dict(notice_label=label,notice_id=meta[label]['notice_id'],title=meta[label]['title'],source_system=meta[label]['source'],original_condition_count=sum(r['source_condition_id'].startswith(label+'-') for r in original74),original_atomic_count=sum(k.startswith(label+'-') for k in byorig),v2_candidate_count=sum(k.startswith(label+'-') for k in bycid),v2_gold_count=sum(k.startswith(label+'-') and bycid[k].get('gold_candidate') is not None for k in bycid),source_sections=sum(s['공고번호']==label for s in sections),source_inventory_count=len(cr),qualification_items=sum(r['audit_scope']=='QUALIFICATION' for r in cr),covered=c['COVERED'],partial=c['PARTIAL'],missing=c['MISSING'],duplicate_groups=sum(d['notice_label']==label for d in duplicates),conflict=c['CONFLICT'],source_insufficient=c['SOURCE_INSUFFICIENT'],out_of_scope=c['OUT_OF_SCOPE'],qualification_missing=core['MISSING'],qualification_partial=core['PARTIAL'],procedural_or_future_missing=sum(r['status']=='MISSING' and r['audit_scope'] in {'PROCEDURAL','POST_SELECTION'} for r in cr),additional_human_review_items=c['MISSING']+c['PARTIAL']+c['SOURCE_INSUFFICIENT'],full_notice_completeness='NOT_CONFIRMABLE_FIXED_EXCERPTS_ONLY',provided_material_review='AI_REVIEWED_NOT_HUMAN_APPROVED',notice_hold='HOLD' if label in {'N02','N08'} else 'NOT_FORMALLY_APPROVED',review_status='UNREVIEWED'))
    csvout(OUT/'notice_completeness_report.csv',notices)
    # All 128 sections are accounted for, including repeated summaries, forms and non-qualification text.
    dispositions=[]
    for index,s in enumerate(sections,1):
        direct=[r['inventory_id'] for r in inventory if r['source_section_number']==index]
        dispositions.append(dict(section_number=index,notice_label=s['공고번호'],chunk_id=s['청크 ID'],source_section=s['원문 구역'],reviewed_for_scope=True,inventory_ids=direct,disposition='CONDITION_OR_SCOPE_ITEMS_LISTED' if direct else 'REPEATED_SUMMARY_OR_FORM_PROCEDURE_SUPPORT_INFORMATION',note='별도 신규 자격을 확인하지 못한 구역. 원문 검수 시 누락 추가 가능; 사람 승인 아님.'))
    (BUILD/'section_dispositions.json').write_text(json.dumps(dispositions,ensure_ascii=False,indent=2),encoding='utf-8')
    unmatched=[k for k in bycid if not reverse[k]]
    assert not unmatched,('Every v2 candidate must have a semantic or scope disposition',unmatched)
    assert {k for r in coverage for k in r['original_source_condition_ids']}=={r['source_condition_id'] for r in original74}
    evidence_count=0
    chunkmap={r['chunk_id']:r['text'] for r in read(CHUNKS)}
    for r in inventory:
        for e in r['evidence']:
            assert e['source_field']==e['chunk_id']+':text'
            assert chunkmap[e['chunk_id']][e['start']:e['end']]==e['quote']
            assert hashlib.sha256(chunkmap[e['chunk_id']].encode()).hexdigest()==e['text_sha256'];evidence_count+=1
    manifest=json.loads(SOURCE.with_name('new_evalset_snapshot_manifest.json').read_text(encoding='utf-8'))
    for p in [SOURCE,CHUNKS]:assert sha(p)==manifest['files'][p.name]['sha256']
    after={k:sha(ROOT/k) for k in protected};assert after==protected
    validation=dict(notices=20,sections_reviewed=len(dispositions),source_inventory=len(inventory),original_atomic_conditions=103,v2_candidates=144,v2_gold_nodes=143,coverage_counts=dict(counts),missing_candidates=len(missing),partial_candidates=len(partial),duplicate_groups=len(duplicates),all_v2_ids_referenced=144,evidence_roundtrips=evidence_count,protected_files=basecount,additional_protected_files=len(protected)-basecount,protected_changed=0,snapshot_manifest_hashes_match=True,source_first_freeze=freeze,final_inventory_sha256=sha(initial),official_scores_computed=False)
    (BUILD/'validation.json').write_text(json.dumps(validation,ensure_ascii=False,indent=2),encoding='utf-8')
    prepare_workbook(inventory,coverage,missing,partial,notices,sections,meta,byorig,reverse,duplicates,dispositions)
    report(validation,notices,duplicates,protected,dispositions)
    print(json.dumps(validation,ensure_ascii=False,indent=2))

def prepare_workbook(inventory,coverage,missing,partial,notices,sections,meta,byorig,reverse,duplicates,dispositions):
    j=lambda x:json.dumps(x,ensure_ascii=False,separators=(',',':'))
    priority=lambda label:(0 if label=='N09' else 1 if label=='N16' else 3 if label in {'N02','N08'} else 2,label)
    nr=[[n['notice_label'],n['notice_id'],n['title'],n['source_system'],n['original_condition_count'],n['original_atomic_count'],n['v2_candidate_count'],n['source_inventory_count'],n['qualification_items'],n['covered'],n['partial'],n['missing'],n['source_insufficient'],n['out_of_scope'],n['duplicate_groups'],n['notice_hold'],n['full_notice_completeness'],'',None,None,'UNREVIEWED'] for n in sorted(notices,key=lambda n:priority(n['notice_label']))]
    allitems={r['inventory_id']:r for r in inventory};allprop={r['inventory_id']:r for r in missing+partial}
    # Review all source units, not just the proposed additions; permits reviewers to challenge COVERED too.
    cr=[]
    for r in sorted(coverage,key=lambda r:(priority(r['notice_label']),r['inventory_id'])):
        inv=allitems[r['inventory_id']];p=allprop.get(r['inventory_id']);proposal=p['structured_value_candidate'] if p else {'action':r['status'],'semantic_condition':r['semantic_condition'],'reason':r['reason']}
        current=[{k:x[k] for k in ['candidate_id','gold_field','gold_operator','gold_value','gold_scope']} for x in r['existing_values']]
        cr.append([p['candidate_id'] if p else r['inventory_id'],','.join(r['original_atomic_condition_ids']),r['notice_id'],r['status'],r['condition_role'],r['audit_scope'],inv['evidence'][0]['quote'],inv['surrounding_context'],j(current),j(r['evidence']),r['reason'],j(proposal),r['applicability_scope'],r['expected_logic'],None,None,None,None,'UNREVIEWED',r['notice_hold']])
    sr=[]
    for s,d in sorted(zip(sections,dispositions),key=lambda x:(priority(x[0]['공고번호']),x[1]['section_number'])):
        sr.append([s['공고번호'],s['청크 ID'].split('#')[0],s['청크 ID'],s['원문 구역'],s['수집된 원문 그대로'],','.join(d['inventory_ids']),d['disposition'],None,None,'UNREVIEWED'])
    vr=[]
    for k,r in sorted(byorig.items(),key=lambda x:(priority(x[0][:3]),x[0])):
        for c in r['candidates']:
            g=c.get('gold_candidate');s=c.get('structured_candidate') or {};minimal={key:s.get(key) for key in ['condition_type','attribute','field','operator','value','applicability_scope','reference_date','reference_date_text','fulfillment_phase','requirement_kind']};gm={key:g.get(key) for key in ['gold_condition_id','category','field','operator','value','value_type','applicability_scope','reference_date','reference_date_type','fulfillment_phase','review_status']} if g else None
            vr.append([k,c['candidate_atomic_condition_id'],r['source_condition_id'],r['notice_id'],r['human_decision'],r['human_reason'],j(minimal),j(gm),','.join(reverse[c['candidate_atomic_condition_id']]),','.join(c.get('unresolved',[])),'UNREVIEWED'])
    issues=[[r['status'],r['inventory_id'],r['notice_id'],r['reason'],r['semantic_condition'],r['expected_logic'],None,None,'UNREVIEWED'] for r in coverage if r['status'] in {'PARTIAL','SOURCE_INSUFFICIENT','CONFLICT'}]
    for label in ['N02','N08']:issues.append(['HOLD',label,meta[label]['notice_id'],'기존 유사사업·데이터누출 검토 HOLD 유지','누락조건 후보 생성과 공고 평가 보류는 별개','독립 중복검수 전 해제 금지',None,None,'UNREVIEWED'])
    for k,r in byorig.items():
        if r['human_decision']=='보류':issues.append(['EXISTING_HOLD',k,r['notice_id'],r['human_reason'],'기존 보류 유지','추가 근거·판단 필요',None,None,'UNREVIEWED'])
    for d in duplicates:issues.append(['DUPLICATE',d['inventory_id'],meta[d['notice_label']]['notice_id'],d['reason'],','.join(d['original_ids']),'동일 의무 중복 집계 금지',None,None,'UNREVIEWED'])
    segments=[]
    for s in sorted(sections,key=lambda s:priority(s['공고번호'])):
        text=s['수집된 원문 그대로'];start=0;part=0
        while start<len(text):
            end=min(start+700,len(text));newlines=[i for i in range(start,end) if text[i]=='\n']
            if len(newlines)>16:end=newlines[15]+1
            elif end<len(text) and newlines:end=newlines[-1]+1
            part+=1;segments.append([s['공고번호'],s['청크 ID'],part,start,end,text[start:end],None,'UNREVIEWED']);start=end
    for s in sections:assert ''.join(r[5] for r in segments if r[1]==s['청크 ID'])==s['수집된 원문 그대로']
    payload={'sheets':[
      dict(name='공고 검수',headers=['공고번호','공고 ID','공고명','데이터 출처','원본 조건 수','기존 원자 조건 수','v2 후보 수','원문 식별 항목 수','자격 관련 항목 수','반영','부분 반영','누락','근거 부족','범위 외','중복 그룹','평가 보류','완전성 확인','추가 누락 조건','검수자','검수 결과','검수 상태'],rows=nr,editable=[17,18,19],wide=[2,16,17]),
      dict(name='조건 검수',headers=['검토 항목 / 신규 후보 ID','원본 원자 조건 ID','공고 ID','대조 상태','조건 역할','검토 범위','원문 근거','주변 문맥 (전체는 원문 검수)','기존 구조화 값','근거 좌표 목록','누락 / 불완전 판단 사유','AI 수정 제안','적용 범위 / 트랙','예상 논리 / 시간 / 예외','검수자 수정값(JSON)','승인 / 수정 / 보류','검수 사유','검수자','검수 상태','공고 HOLD'],rows=cr,editable=[14,15,16,17],wide=[6,7,8,9,10,11,12,13,14,16]),
      dict(name='원문 검수',headers=['공고번호','공고 ID','청크 ID','원문 구역','고정 원문 내용','식별 항목 참조','구역 검토 결과','추가 누락 조건','검수 메모','검수 상태'],rows=sr,editable=[7,8],wide=[4,5,7,8]),
      dict(name='기존 조건 대조',headers=['기존 원자 조건 ID','v2 후보 ID','원본 조건 ID','공고 ID','기존 사람 검수 결과','기존 사람 검수 사유','v2 구조화 값','v2 Gold 후보','원문 식별 항목 참조','기존 미확정 항목','공식 검수 상태'],rows=vr,editable=[],wide=[5,6,7,8,9]),
      dict(name='미해결 이슈',headers=['이슈 유형','검토 대상 ID','공고 ID','미해결 사유','기존 관계 / 수정 방향','사람 확인 사항','검수 메모','검수자','검수 상태'],rows=issues,editable=[6,7],wide=[3,4,5,6]),
      dict(name='원문 이어보기',headers=['공고번호','청크 ID','연속 구간','시작 좌표','종료 좌표','원문 구간','검수 메모','검수 상태'],rows=segments,editable=[6],wide=[5,6])
    ]}
    (BUILD/'payload.json').write_text(j(payload),encoding='utf-8')

def report(v,notices,duplicates,protected,dispositions):
    c=v['coverage_counts'];coremiss=sum(n['qualification_missing'] for n in notices);procedural=sum(n['procedural_or_future_missing'] for n in notices)
    text=f'''# 공고20건 고정 원문 누락 조건 검토

2026-12-07. AI가 고정 제공자료를 전수 읽어 작성한 추가 사람 검수 초안이다. 기존 사람 검수38승인/55수정/10보류와 공식 UNREVIEWED 상태는 보존했다. 공식 Gold 편입, 승인 변경, 추출기 튜닝, 성능 재평가는 실행하지 않았다.

## 검토 범위와 결과

20개 공고, 고정 원문128구역·청크128건을 검토했다. 원문에서 먼저 {v['source_inventory']}개 의미 항목을 작성·해시 고정한 뒤 기존103원자조건과 v2후보144건/Gold143건을 대조했다. 지원 내용·우대·선정·면책은 필수 자격과 구분했다.

|대조 상태|항목 수|
|---|---:|
'''
    for k in ['COVERED','PARTIAL','MISSING','DUPLICATE','CONFLICT','SOURCE_INSUFFICIENT','OUT_OF_SCOPE']:text+=f"|{k}|{c.get(k,0)}|\n"
    text+=f'''
신규 누락 후보 {v['missing_candidates']}건, 부분반영 수정 후보 {v['partial_candidates']}건이다. 누락 중 자격 관련 항목은 {coremiss}건, 접수 절차·일정·선정 후 이행 항목은 {procedural}건이다. 이들을 합쳐 신규 필수 신청자격 수나 FN이라고 보고하지 않는다. 지원금 인정 범위 및 보험 면책은 별도 OUT_OF_SCOPE로 남겼다. 근거 부족 {c['SOURCE_INSUFFICIENT']}건은 억지 구조화하거나 분모에서 제거하지 않았다.

국소 의미가 값·scope에 보존된 경우 COVERED로 보았으며, 단순 인용문·CONTEXT·부모 human_instruction에만 있는 의미는 포함으로 승인하지 않았다. null 값, 일부 속성·트랙·시간 상속 누락, 열린 기준은 PARTIAL 또는 SOURCE_INSUFFICIENT로 구분했다. COVERED도 공고 전체 AST나 운영 실행 가능성을 인증하지 않는다. 신규 후보는 review-only predicate와 명시된 수치 파라미터만 제공하고 운영 field는 미확정으로 둔다. 운영 Gold 스키마 통과를 주장하지 않는다.

원문 의미 항목은 여러 원자 predicate를 묶을 수 있으므로 192와144를 일대일 비교하지 않는다. 원문 반복(API 요약/첨부/제목)은 의미 목록에 중복 추가하지 않았다. 기존 후보의 겹침은 별도 {len(duplicates)}개 중복 그룹으로 기록했고, 주 상태와 다시 합산하지 않는다. 확정적 CONFLICT {c.get('CONFLICT',0)}건은 상충 부재의 보증이 아니며 미해석 사항을 보류했다.

## 중점 확인

- N02: 허위·부정 신청, 사행성 제조업, 기타 부적합 판단과 임대공장 증빙·보험기간·사후 유지의무를 별도로 제안했다. 공장등록 예외는 C04/C05 중복 그룹을 보존했다. N02 공고 전체 HOLD 유지.
- N08: 휴폐업, 허위 서류, 기타 부정 신청이 기존 체납·업종 조건으로 대체되지 않는다. 허위 서류와 넓은 부정신청 범위의 중첩을 사람 검수한다. N08 HOLD 유지.
- N09: 창업·벤처 이외 지방이전·유망서비스·농식품기술·수출·해외진출·고용창출·기업가형 소상공인 트랙 및 추천 후 절차·제약이 빠졌다. 지역주력41업종·신성장284품목·소부장법·참고1은 외부 기준 미확보. 전체 트랙 OR를 임의 확정하거나 모든 조건을 AND로 묶지 않았다.
- N16: 고정 자료는 지식기반/IT/BT 벤처·SME 및 IT/BT 대기업 지사·부설연구소 두 범위만 확인한다. 대학·공공기관·비영리기관을 임의 추가하지 않았다. 건물 BF·제로에너지 인증과 충주 시설주소는 신청기업 자격이 아니다.
- N17: 신청제외 참조 문장만 있고 전체목록이 없다. N17-C05-A01 Gold null 및 생성 보류 유지. 대표 참석·관리비 선납은 선정·입주 단계 의무로 구분했다.
- N04: 비상장 조건은 기존 사람 의견/원문에 있지만 v2 분할 leaf에는 승계진행·희망·중소기업만 있어 부분 반영으로 분류했다.
- N19: 스타트업·창업기업과 소상공인 대상 누락 및 허위·과장·검증곤란 콘텐츠 제한을 추가 검수한다. 기존 사람의 대상별 OR 해석을 변경하지 않고 전체 적용범위 미확정으로 남겼다.
- N20: 법2조 중소기업·예비창업 대상 및 회차별 방문 예외·신청서 기재 의무를 별도 검수한다.

## 공고별 결과

전 공고의 전체 원문·외부첨부 완전성이 인증되지 않아 전체 공고 완전성 확정은20건 모두 불가하다. 제공된128구역의 AI 검토를 완료했다는 의미이며 전체 신청자격 완전성이나 독립 사람 검수를 뜻하지 않는다.

|공고|기존 원자/v2|식별 항목|반영|부분|누락|근거부족|범위외|전체완전성|
|---|---:|---:|---:|---:|---:|---:|---:|---|
'''
    for n in notices:text+=f"|{n['notice_label']}|{n['original_atomic_count']}/{n['v2_candidate_count']}|{n['source_inventory_count']}|{n['covered']}|{n['partial']}|{n['missing']}|{n['source_insufficient']}|{n['out_of_scope']}|확정불가{' HOLD' if n['notice_hold']=='HOLD' else ''}|\n"
    text+='''
## 검증 및 검수 방법

condition_coverage_review.csv는 독립 목록 전 항목의 의미 비교·기존 ID·값·근거·판단 사유를 보존한다. missing/partial JSONL은 비교 상태별 후보이며 원문 quote, 전체 청크, code-point/end-exclusive 좌표, 적용범위·논리 초안을 포함한다. 부분 후보는 기존 predicate를 지우거나 새 Gold로 대체하지 않는다. 후보의 original IDs 및 v2 IDs는 변경 전후 연결 관계다.

엑셀은 공고 검수 → 조건 검수 → 원문 검수 → 기존 조건 대조 → 미해결 이슈 순서다. N09/N16을 먼저, N02/N08은 HOLD로 뒤에 배치했다. 조건 검수에는 모든 원문 식별 항목을 넣어 COVERED 판정도 반박할 수 있게 했다. 기존103 검수와 같은 승인/수정/보류, 검수자 수정값(JSON), 검수 사유, 검수자 열은 비워 두었다. 원문 검수에는128구역 전체를 그대로 넣고 신규 누락 기입란을 뒀다. 기존 조건 대조144행은 원본103조건·사람 의견·v2 값의 대응을 보존한다. 추출기A179후보나 A/B/C 평가 결과는 읽거나 노출하지 않았다.

사람은 필수자격을 먼저 검수하고 절차·일정·미래이행은 별도로 포함 정책을 결정한다. 지원·선정·우대·보험 면책은 자격과 분리한다. 외부기준과 불완전 문장은 보류하고 추가 원본 확보 전 확정하지 않는다. 모든 신규 항목은 UNREVIEWED이며 엑셀 선택으로 공식 상태가 자동 변경되지 않는다.

'''
    text+=f"검증:20공고/128구역, 원본103조건 ID, 후보144 ID 연결 및 Gold143 존재 확인. 사람 집계38/55/10 및 검수사유103건 원본과 일치. source-field=chunk_id+:text. 신규 근거 {v['evidence_roundtrips']}건의 원문 slice·SHA-256 round-trip 일치. 고정 snapshot manifest의 sections/chunks 해시 일치. 기존 보호71파일 및 추가 보호{v['additional_protected_files']}파일 변경0건. 기존10보류·N02/N08 HOLD·N17-C05 Gold 부재 유지. 신규 후보/ID 참조 검증만 수행했고 기존 운영 코드·스키마·평가기 실행은 없었다.\n"
    text+='\n독립 목록의 최초 해시는 아래 보존했다. N19 말미 `기사 게재` 인용은 앞선 동일 어구 대신 마지막 독립행으로 좌표만 정정했으며 의미 목록은 바꾸지 않았다. 최종 파일 해시는 별도로 기록한다.\n\n'
    text+=f"- 원문 sections SHA-256: `{sha(SOURCE)}`\n- chunks SHA-256: `{sha(CHUNKS)}`\n- 최초 독립 목록 SHA-256: `{v['source_first_freeze']['inventory_sha256']}`\n- 최종 독립 목록 SHA-256: `{v['final_inventory_sha256']}`\n"
    text+='\n## 고정 구역 검토 추적\n\n|구역번호|공고|원문 구역|직접 식별 항목|기타 구역 처리|\n|---:|---|---|---|---|\n'
    for d in dispositions:text+=f"|{d['section_number']}|{d['notice_label']}|{d['source_section']}|{', '.join(d['inventory_ids']) or '—'}|{'조건·범위 항목 식별' if d['inventory_ids'] else '요약 중복/양식/절차/지원 안내, 원문 시트 보존'}|\n"
    text+='\n## 보호 파일 해시 확인\n\n최초71파일은 직전 v2 검증의 보호 목록·해시와 일치하며, 작업 전후 추가 보호 파일도 비교했다.\n\n|파일|작업 전후 SHA-256|\n|---|---|\n'
    for k,h in sorted(protected.items()):text+=f'|{k}|`{h}`|\n'
    (OUT/'missing_condition_audit_report.md').write_text(text,encoding='utf-8')

if __name__=='__main__':
    if sys.argv[1]=='inventory':frozen_inventory()
    elif sys.argv[1]=='audit':audit()
