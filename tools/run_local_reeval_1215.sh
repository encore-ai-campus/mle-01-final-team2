#!/usr/bin/env bash
# 로컬 답변 모델(RunPod vLLM, VLLM_MODEL) 재평가 일괄 실행(2026-12-15).
# 답변·라우팅·쿼리 생성 = config/models.eval_local.yaml(로컬 모델), 채점(RAGAS 방식) = config/models.eval.yaml(gpt-6-luna, 사용자 결정).
# 설정은 12-08 종합(hyb_v2_prompt04_trim_gpt_1208)·12-14 그래프 근거(b4·holdout)와 같게 둔다. Aura는 읽기 전용.
# 사용: [REPS="1"] bash tools/run_local_reeval_1215.sh [단계...]   단계: qa160 b4 holdout routing t2c (없으면 전부), REPS: 반복 회차(기본 1 2 3)
set -u
cd "$(dirname "$0")/.."
PY=${PY:-../../../.venv/Scripts/python.exe}
export PYTHONIOENCODING=utf-8
export VLLM_MAX_CONCURRENCY=${VLLM_MAX_CONCURRENCY:-1}   # 공유 RunPod 서버 부하를 줄이려고 로컬 모델 동시 요청 1개(12-15 팀 요청). 지연 숫자는 운영보다 크다
export RAG_INDEX_DIR=${RAG_INDEX_DIR:-$(cd ../../.. && pwd)/data/index}   # 워크트리에는 dense 색인이 없어 메인 체크아웃 것을 쓴다
LOCAL=config/models.eval_local.yaml
JUDGE=config/models.eval.yaml
# NOTICE_QA_SINGLE_FIX=0: single 보정(근거 없는 답 거절·순번 근거 변환) 끄기(1차 평가 = 보정 전)
CRAG=${CRAG:-v2}   # 공고 질의 구조: v2(지금 운영, 모델 5번) / single(답변 1번, 12-15)
TAG=${TAG:-local_1215}
RT=${RT:-local_1215}   # 라우팅·Text2Cypher·가드 결과 이름표
QA=data/eval/notice_qa/v1/runs/$TAG
GF=data/eval/notice_qa/v1/runs/graph_facts_$TAG
HO=data/eval/notice_qa/holdout_v1/runs/$TAG
mkdir -p "$QA" "$GF" "$HO" data/eval/routing/v1/runs data/eval/text2cypher/v1/runs
STEPS=${*:-qa160 b4 holdout routing t2c}
REPS=${REPS:-1 2 3}   # 반복 회차(예: REPS=1 이면 1회차만, REPS="2 3"이면 나머지)
log(){ echo "[$(date +%H:%M:%S)] $*"; }

run_qa(){ # $1 out, 나머지 = eval_notice_qa run 인자
  local out=$1; shift
  if [ -s "$out" ]; then log "skip(있음) $out"; else
    log "run $out"; MODELS_CONFIG=$LOCAL "$PY" tools/eval_notice_qa.py run --crag "$CRAG" --out "$out" "$@" 2>&1 | tail -3; fi
  local rg="${out%.json}_ragas.json"
  if [ -s "$rg" ]; then log "skip(있음) $rg"; else
    log "judge $out"; MODELS_CONFIG=$JUDGE "$PY" tools/eval_ragas.py judge "$out" 2>&1 | tail -2; fi
}

for s in $STEPS; do case $s in
  qa160)  for i in $REPS; do [ "$i" = 1 ] && run_qa "$QA/v1_full.json" || run_qa "$QA/v1_full_$i.json"; done ;;
  b4)     for i in $REPS; do
            RAG_GRAPH_BOOST=4 run_qa "$GF/b4_off_$i.json" --qtypes 신청자격,제외대상
            RAG_GRAPH_BOOST=4 run_qa "$GF/b4_onv4_$i.json" --qtypes 신청자격,제외대상 --graph
          done ;;
  holdout) for i in $REPS; do
            RAG_GRAPH_BOOST=4 run_qa "$HO/off_$i.json" --gold data/eval/notice_qa/holdout_v1/questions.jsonl
            RAG_GRAPH_BOOST=4 run_qa "$HO/on_$i.json" --gold data/eval/notice_qa/holdout_v1/questions.jsonl --graph
          done ;;
  routing) for c in cases holdout_draft holdout2_draft; do
            log "routing $c"; MODELS_CONFIG=$LOCAL "$PY" tools/eval_routing.py run --router --cases data/eval/routing/v1/$c.jsonl \
              --out data/eval/routing/v1/runs/${RT}_$c.json 2>&1 | tail -4
          done ;;
  t2c)    log "text2cypher run"; MODELS_CONFIG=$LOCAL "$PY" tools/eval_text2cypher.py run --out data/eval/text2cypher/v1/runs/t2c_$RT.json 2>&1 | tail -4
          log "text2cypher holdout"; MODELS_CONFIG=$LOCAL "$PY" tools/eval_text2cypher.py run --questions data/eval/text2cypher/v1/holdout_draft.jsonl --out data/eval/text2cypher/v1/runs/holdout_$RT.json 2>&1 | tail -4
          log "text2cypher redteam"; MODELS_CONFIG=$LOCAL "$PY" tools/eval_text2cypher.py redteam --out data/eval/text2cypher/v1/runs/redteam_$RT.json 2>&1 | tail -4 ;;
  guard)  log "guard e2e(v1 청크 공격, 판정 gpt-6-luna)"; MODELS_CONFIG=$LOCAL NOTICE_QA_CRAG=$CRAG "$PY" tools/eval_guard_e2e.py \
            --dataset data/eval/guard/v1/redteam.jsonl --arms guarded --reps 1 --out data/eval/guard/v1/e2e_$RT.json 2>&1 | tail -6 ;;
  *) log "모르는 단계 $s" ;;
esac; done
log "끝"
