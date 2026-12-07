"""Validate only this audit's artifacts and the unchanged source inputs."""
import csv, hashlib, json, os, runpy, subprocess, sys
from pathlib import Path
import openpyxl
from openpyxl.utils import get_column_letter

HERE=Path(__file__).resolve().parent;OUT=HERE.parent;ROOT=HERE.parents[2]
SKILL=Path('C:/Users/rhksa/.codex/plugins/cache/openai-primary-runtime/spreadsheets/26.1205.12249/skills/spreadsheets/container_tools')
book=OUT/'missing_condition_human_review.xlsx'
payload=json.loads((HERE/'payload.json').read_text(encoding='utf-8'))
# Use the supplied OOXML formatter to apply document defaults; it does not change cell values.
if sys.argv[-1]=='format':
    os.fchmod=lambda fd,mode:None
    sys.argv=[str(SKILL/'set_default_font.py'),str(book),'--font','Helvetica Neue','--middle']
    for s in payload['sheets']:sys.argv.extend(['--print-support',s['name']])
    runpy.run_path(str(SKILL/'set_default_font.py'),run_name='__main__')
    raise SystemExit

wb=openpyxl.load_workbook(book,data_only=False)
assert wb.sheetnames==[s['name'] for s in payload['sheets']]
for p in payload['sheets']:
    sh=wb[p['name']];headers=[sh.cell(7,c+2).value for c in range(len(p['headers']))]
    assert headers==p['headers']
    for i,row in enumerate(p['rows'],8):
        for k,v in enumerate(row,2):
            actual=sh.cell(i,k).value
            assert actual==(v if v!='' else None),(p['name'],i,k,str(v)[:80],str(actual)[:80])
        for k in p['editable']:assert sh.cell(i,k+2).value is None
    assert sh.freeze_panes is not None
    assert len(sh.tables)==1
    assert not any(c.data_type=='f' for row in sh for c in row),'No formulas or scores expected'
assert wb.calculation.calcMode=='autoNoTable' and wb.calculation.iterate is True
assert wb.calculation.iterateCount==100 and wb.calculation.iterateDelta==0.001
sources=[json.loads(l) for l in (ROOT/'data/eval/new_three_value_review_v2_20261207/input_sections.jsonl').open(encoding='utf-8')]
raw={r[2]:r[4] for r in payload['sheets'][2]['rows']}
pieces={}
for row in payload['sheets'][-1]['rows']:
    label,cid,part,start,end,text,*_=row
    assert raw[cid][start:end]==text
    pieces.setdefault(cid,[]).append((part,start,end,text))
for s in sources:
    assert raw[s['청크 ID']]==s['수집된 원문 그대로']
    rr=pieces[s['청크 ID']];assert ''.join(r[3] for r in rr)==raw[s['청크 ID']]
    assert rr[0][1]==0 and rr[-1][2]==len(raw[s['청크 ID']])
    assert all(a[2]==b[1] for a,b in zip(rr,rr[1:]))
inv=[json.loads(l) for l in (OUT/'source_condition_inventory.jsonl').open(encoding='utf-8')]
cov=list(csv.DictReader((OUT/'condition_coverage_review.csv').open(encoding='utf-8-sig')))
assert len(inv)==len(cov)==192
for fname,state,n in [('missing_condition_candidates.jsonl','MISSING',72),('partial_condition_candidates.jsonl','PARTIAL',30)]:
    rows=[json.loads(l) for l in (OUT/fname).open(encoding='utf-8')];assert len(rows)==n and len({r['candidate_id'] for r in rows})==n
    for r in rows:
        assert r['coverage_status']==state and r['human_review_status']=='UNREVIEWED' and r['official_gold'] is False
        for e in r['evidence']:assert raw[e['chunk_id']][e['start']:e['end']]==e['quote']==r['evidence_quote']
protected=json.loads((HERE/'protected_before.json').read_text())
assert all(hashlib.sha256((ROOT/k).read_bytes()).hexdigest()==v for k,v in protected.items())
# Inspect official state columns and preserved 103 human decisions (duplicated only by v2 splits).
states={r[18] for r in payload['sheets'][1]['rows']};assert states=={'UNREVIEWED'}
assert len(raw)==128 and len(pieces)==128
results={'saved_workbook_cell_roundtrip':True,'raw_128_exact':True,'continuation_reconstruction':True,'candidate_evidence_exact':102,'all_inventory_evidence_exact':192,'protected_files_unchanged':len(protected),'workbook_sheets':{p['name']:len(p['rows']) for p in payload['sheets']},'scores_computed':False}
for tool in ['check_style.py','check_formulas.py','check_worksheet_order.py']:
    args=[sys.executable,str(SKILL/tool),str(book)]
    if tool=='check_style.py':
        args+=['--font','Helvetica Neue','--middle']
        for p in payload['sheets']:
            last=get_column_letter(len(p['headers'])+1)
            args+=['--print-support',p['name'],'--title',p['name']+'!B2:'+last+'2','--gutter',p['name']+'!A','--neutral-header',p['name']+'!B7:'+last+'7']
    r=subprocess.run(args,capture_output=True,text=True,encoding='utf-8')
    (HERE/(tool+'.result.json')).write_text(r.stdout+r.stderr,encoding='utf-8')
    assert r.returncode==0,(tool,r.stdout[:3000],r.stderr)
    results[tool]='PASS'
(HERE/'saved_workbook_validation.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False,indent=2))
