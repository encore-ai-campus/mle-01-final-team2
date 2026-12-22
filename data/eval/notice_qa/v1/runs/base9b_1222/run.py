"""12-16 저장 실행의 검색 결과를 그대로 넣고 답변만 기본 9B로 다시 받는다. 사용: run.py <저장소> <.env> <out> [qid,...]"""
import sys,os,json,asyncio,time,datetime
from pathlib import Path
root,envf,out=sys.argv[1:4]; want=set(sys.argv[4].split(',')) if len(sys.argv)>4 else None
sys.path.insert(0,root); os.chdir(root)
from dotenv import dotenv_values
e=dotenv_values(envf)
for k in ('VLLM_BASE_URL','VLLM_API_KEY'): os.environ[k]=e[k]
for k in ('VLLM_MODEL','VLLM_NOTICE_MODEL'): os.environ.pop(k,None)
os.environ['MODELS_CONFIG']=str(Path(__file__).with_name('models.yaml')); os.environ['NOTICE_QA_CRAG']='single'
import tools.eval_crag as EC, tools.eval_notice_qa as EQ, agent.rag as RAG
prev={r['qid']:r for r in json.load(open('data/eval/notice_qa/v1/runs/ftnat_1216/v1_full.json',encoding='utf-8'))['rows']}
cur={}; box={}
class Replay:
    dense_ready=True
    def __init__(s,chunks,bm25): s.by={c['chunk_id']:c for c in chunks}
    def search_detailed(s,q,allowed=None,k=10,*a,**kw):
        hits=[{'chunk':s.by[i],'score':1.0-n*0.01,'rank_bm25':n+1,'rank_dense':n+1,'dense':None} for n,i in enumerate(prev[cur['qid']]['retrieved']) if i in s.by][:k]
        return {'hits':hits,'mode':'hybrid','rows':hits}
def fe(chunks,bm25,*a,**kw): box['r']=Replay(chunks,bm25); return box['r']
RAG.from_env=fe
gold=[g for g in EQ.load_jsonl(Path('data/eval/notice_qa/v1/questions.jsonl')) if (g['qid'] in want if want else prev[g['qid']]['kind']=='unanswerable')]
async def main():
    graph,router,_=EC.build('single',True)
    rows=[]
    for g in gold:
        cur['qid']=g['qid']; router.reset(); t=time.perf_counter()
        try: res=await EQ.run_one(graph,g['question'],g['notice_id'])
        except Exception as x: res={'retrieved':[],'context':[],'cited':[],'outcome':'error','reason_code':None,'provider':None,'banners':[],'text':'','error':type(x).__name__}
        p=prev[g['qid']]
        rows.append({**{k:g[k] for k in('qid','notice_id','kind','stratum','qtype','question','chunk_ids')},**res,'seconds':round(time.perf_counter()-t,2),'llm_calls':router.calls,'same_retrieved':res['retrieved']==p['retrieved'],'same_context':res['context']==p['context']})
        r=rows[-1]; print(r['qid'],r['kind'],r['outcome'],r['reason_code'],r['provider'],'호출',r['llm_calls'],'검색같음',r['same_retrieved'],r['seconds'],'초',r.get('error') or '',flush=True)
        if r['outcome']=='error' or (r['provider']=='rule_template' and r['llm_calls']==0): print('  확인 필요')
        json.dump({'made_at':datetime.datetime.now().isoformat(timespec='seconds'),'model':'Qwen/Qwen3.5-9B','crag':'single','retrieval':'replay ftnat_1216','rows':rows},open(out,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
        await asyncio.sleep(0.3)
asyncio.run(main())
