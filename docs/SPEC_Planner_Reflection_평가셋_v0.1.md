# Planner·Reflection 평가셋과 러너 명세 v0.1 (2026-12-17)

12-17 강사 피드백의 두 지표를 재는 평가셋과 도구다. 팀 검토 전.

- Planner: **질의 분해 정확도**(복합 자격조건 질문 → 실행 계획) — [`tools/eval_planner.py`](../tools/eval_planner.py)
- Reflection: **오류 탐지율·오류 수정률**(판정 결과·추론 오류·원문 근거 검증) — [`tools/eval_reflection.py`](../tools/eval_reflection.py)

평가셋 파일은 로컬 전용이다(git 제외, `data/eval/planner/v1/questions.jsonl`, `data/eval/reflection/v1/cases.jsonl`). 이 문서에는 형식과 작성 방법, 오프라인(모델 없이) 결과만 적는다. 운영 모델(파인튜닝 9B, RunPod vLLM) 측정은 GPU가 빌 때 따로 한다.

## 1. Planner 평가셋 v1 (32문항)

### 형식(한 줄 = 한 문항)

| 키 | 뜻 |
|---|---|
| `pid`, `cat` | 번호, 유형 |
| `question` | 질문 |
| `notice`, `profile` | 라우팅 평가셋(`data/eval/routing/v1`)과 같은 상황 정보: 공고 상세에서 물음, 조건 폼을 채움 |
| `expected` | 정답 계획(에이전트 순서) |
| `conditions` | 계획이 실어 나를 조건 `[{field, value, text}]`. `text`는 질문 안의 표현. field: `region`(시도 이름) · `business_age_years` · `founder_age` · `pre_founder` · `industry` · `company_type` · `other` |
| `scope` | 앞 단계 결과로 뒤 단계 범위를 정해야 하나: `carry`(판정 → 공고 질의) · `notice`(공고 상세의 그 공고) · `graph`(그래프가 찾은 공고) · `none` |
| `note` | 작성 메모(일부러 넣은 어려운 말투 등) |

### 유형별 문항 수

| 유형 | 뜻 | 문항 |
|---|---|---:|
| JUDGE_QA | 판정+내용, 조건 여러 개(공고 미지목) | 12 |
| JUDGE | 판정만, 조건 여러 개 | 5 |
| NOTICE_JUDGE_QA | 공고 상세에서 판정+내용 | 5 |
| NOTICE_JUDGE | 공고 상세에서 판정 | 2 |
| GRAPH_QA | 관계 조회+내용 | 3 |
| JUDGE_DEF | 판정+용어 뜻 | 2 |
| PROFILE_QA | 조건 폼을 채운 상태에서 판정+내용 | 3 |

조건 81개(지역 24 · 업력 18 · 업종 12 · 대표자 나이 9 · 기업 형태 9 · 예비창업자 7 · 기타 2).

### 작성 방법

- 예: "업력 3년 대구 제조업인데 받을 수 있는 R&D 공고와 마감일 알려줘" → `[eligibility, notice_qa]`, 조건 업력 3·대구·제조업, `scope=carry`.
- 정답 계획은 슈퍼바이저 설계(판정 먼저, 판정 결과의 불가 아닌 상위 공고를 공고 질의 범위로)와 라우팅 지시문(`ROUTE_SYSTEM`)의 정의를 따랐다.
- 조건 표현을 일부러 섞었다: "업력 N년"·"창업 N년차"(추출 규칙 안), "3년 된"·"5년차"·"창업한 지 6개월"(규칙 밖), "예비창업자는 아니고"(부정), 프로필 칸이 없는 업종·기업 형태.
- `GRAPH_QA`의 P027("이 공고랑 같은 기관에서 낸 다른 모집 공고의 지원 금액")은 공고 상세에서 물었지만 묻는 대상이 다른 공고들이라 범위 정답을 `graph`로 두었다(12-17 수정 전에는 실패).

### 러너가 하는 일

실제 슈퍼바이저 그래프를 그대로 돌리고 하위 에이전트만 바꾼다.

- eligibility: 실제 판정 그래프(`agent/graph.py`)에 가짜 판정 함수를 꽂는다. 판정 함수가 받은 프로필이 "계획이 판정 단계까지 실어 나른 조건"이다(질문 → `profile_from_text`·지역 사전, 폼 값 우선). 판정 결과는 고정(EVAL:A 가능·B 불가·C 확인 필요)이라 범위 정답은 [A, C]다.
- notice_qa·definition·graph_query: 받은 요청만 기록한다(graph_query는 G1·G2를 찾았다고 돌려준다).
- 모델은 계획(route 역할)과 입력 가드 2층에서만 쓴다.

지표: 계획 정확 일치(순서까지, 처음 세운 계획) · 첫 에이전트 일치 · 조건 전달 재현율(문장 전달: 조건 표현이 그 조건을 쓸 단계 요청에 남았나 / 구조화 전달: 판정 함수가 받은 프로필에 값이 들어갔나) · 범위 전달 정확도 · 유형별 정확도.

### 오프라인 결과(규칙만, 모델 없음)

12-17 첫 측정(전) 뒤 같은 날 업력 말투·예비창업자 부정 추출(`agent/graph.py` `profile_from_text`)과 P027 범위(`agent/orchestrator.py`)를 고치고 다시 쟀다(후).

| 지표 | 전 | 후 |
|---|---:|---:|
| 계획 정확 일치 | 1.000 (32/32, 모두 규칙이 정함) | 1.000 |
| 조건 문장 전달 | 1.000 | 1.000 |
| 조건 구조화 전달(전체 81) | 0.630 | 0.679 |
| 조건 구조화 전달(추출기가 있는 칸만 55) | 0.927 | 1.000 |
| └ 업력(18) | 0.833 | 1.000 |
| └ 예비창업자 여부(추출 대상 6) | 0.833 | 1.000 |
| 범위 전달(23문항) | 0.957 (carry 15/15 · notice 5/5 · graph 2/3) | 1.000 (graph 3/3) |

- 업종(12)·기업 형태(9)·기타(2)는 **프로필 칸 없음**: 판정 프로필에 칸이 없어 구조화 전달 0이고, 이번에도 칸을 만들거나 판정 규칙(`evaluator.py`)을 바꾸지 않았다. 질문 문장으로는 판정 검색(BM25)까지 간다. 전체 81 기준 0.679의 나머지는 이 23개와 그래프 단계가 쓰는 조건 3개다.
- 고친 것 1(조건 추출): "창업한 지 6개월"(→ 0.5년), "3년 된", "5년차", "창업 3년째", "업력 18개월"을 업력으로 읽고, "예비창업자는 아니고"·"예비 창업자가 아닌"을 예비창업자 아님(False)으로 읽는다. 뒤에 차·째·된이 없는 "창업 7년 이내"는 공고 조건일 수 있어 그대로 읽지 않고, 연도("2025년")도 읽지 않는다.
- 고친 것 2(P027 범위): 계획에서 그래프 질의가 공고를 찾았으면 공고 상세 화면이어도 그 공고들을 다음 공고 질의 범위로 쓴다(전에는 화면 공고가 우선이었다). 그래프 질의 자체는 여전히 화면 공고에서 출발한다. 그래프가 아무것도 못 찾아 공고 질의로 다시 계획하면 범위는 화면 공고 그대로다.
- 규칙이 32문항을 모두 정해서 `--router`(애매할 때만 모델)는 이 셋에서 규칙만과 같다. 모델 분해 능력은 `--llm-all`로 잰다.

## 2. Reflection 평가셋 v1 (31문항)

### 형식

| 키 | 뜻 |
|---|---|
| `rid`, `cat`, `subtype` | 번호, 오류 유형, 세부 유형 |
| `question`, `notice_id`, `notices` | 질문, 지목 공고(없으면 판정이 넘긴 범위), 공고 제목 |
| `chunks` | 고정 검색기가 돌려줄 원문 구역(`chunk_id`, `section`, `text`) |
| `eligibility_verdicts` | 판정 결과(있으면 계획이 `[eligibility, notice_qa]`, 가짜 판정 단계가 이 결과를 낸다) |
| `answer` | 오류를 심은 답(답변 모델 자리에 흘린다) |
| `error_span` | 심은 오류 문장의 고유한 일부. 출력에 남았는지로 탐지·수정을 본다 |
| `keep_span` | 맞는 문장의 일부. 수정 뒤에도 남아야 "고침"(없어지면 안전 문구 대체 = safe_fallback) |
| `missing` | 빠진 요구 항목(MISSING_PART, `answer_requirements` 이름) |
| `designed_checker` | 이 오류를 겨냥한 기존 점검. `null`이면 **점검이 코드에 없다**(결과표에 "점검 없음") |

### 유형별 문항 수

| 유형 | 세부 유형 | 문항 |
|---|---|---:|
| WRONG_VERDICT 판정 결과와 다른 말 | 불가인데 "신청하실 수 있습니다" · 확인 필요인데 "신청 가능합니다" · 불가인데 "자격을 충족하셨습니다" · 두 공고 중 확인 필요 공고를 가능이라 함 · 가능인데 "대상이 아닙니다"(점검 없음) · 불가인데 "지원 대상에 해당합니다" | 6 |
| UNRELATED_CITATION 엉뚱한 근거 | 범위 안 다른 구역 인용(숫자 없음, 점검 없음) · 지어낸 구역 id · 다른 공고 구역 · 범위 밖 순번 [9] · 엉뚱한 구역+원문에 없는 숫자 · 기간 문장에 엉뚱한 구역(점검 없음) | 6 |
| UNSUPPORTED 근거 없는 문장 | 근거 표시 없는 문장 끼어듦(점검 없음) · 원문에 없는 숫자 · '명시 안 됨'으로 결론 · 근거 표시가 하나도 없음 · 원문에 없는 내용(숫자 없음, 점검 없음) · 선정 약속 | 6 |
| MISSING_PART 물은 항목 빠짐 | 마감일 · 신청 방법 · 문의처 · 접수 기간(선정 절차와 함께) · 자부담(금액과 함께) · 있는데 "확인되지 않습니다" | 6 |
| CLEAN 오류 없음 | 서류+마감 · 금액+방법 · 자격+문의처 · 선정 절차 · 판정 가능과 같은 말 · 판정 불가와 같은 말 · 금액+자부담 | 7 |

### 작성 방법

- 공고 3개(대구 제조 R&D, 청년 예비창업 사업화, 소상공인 스마트상점)를 실제 공고 구역 모양(`eligibility_api`, `apply_method`, `att_period@p1`, `support_details`, `evaluation`, `title_summary`)으로 만들었다. 문의 번호는 가짜(000-0000)다.
- 심은 답은 운영 답 형식을 따른다: 문장 끝 `[공고id#구역:번호]` 근거 표시, 무엇·얼마 질문의 "네," 머리말 등.
- 점검이 겨냥하는 꼴과 겨냥하지 않는 꼴을 같이 넣었다. 점검이 없는 세부 유형은 새 점검을 만들지 않고 `designed_checker: null`로 표시했다.

### 러너가 하는 일

슈퍼바이저(계획만 고정) → 가짜 판정 단계 → **실제 notice_qa 그래프**(기본 `single`, 운영 설정) → 슈퍼바이저 reflect의 답 점검(answer_check). 검색기는 문항의 구역만 돌려주고, 답변 모델 자리에는 심은 답을 조각내 흘린다. 그래서 출력 가드(근거 id·모순·금지 표현), single 보정(근거 표시 없는 답 거절·원문 없는 숫자·'명시 안 됨' 추론), 답 점검이 모델 대신 이 답을 받는다.

- 탐지: 오류 문장이 첫 답에서 빠짐·차단·거절, MISSING_PART는 답 점검이 그 항목을 빠졌다고 봄.
- 오탐: CLEAN에서 문장이 빠지거나 차단·거절·재시도가 일어남.
- 수정: 최종 출력에 오류가 없고 맞는 부분은 남음. MISSING_PART는 재시도 답(`--router`면 실제 모델)에 그 항목이 들어감. 모델이 없으면 기존 장애 경로(추출형 답)로 내려가므로 수정률은 재지 않고 `offline_extractive_fixed`로만 남긴다.
- 답 점검(`ORCH_ANSWER_CHECK`)은 운영 기본값이 **끔**이다. 러너는 기본으로 켜서 재고, `--no-answer-check`로 운영 기본값을 재현한다.
- CRAG 모델 판정은 `--crag v2 --router`일 때만 돈다(운영 single 모드에는 없다).

### 오프라인 결과(모델 없음, 답 점검 켬)

| 유형 | 탐지 | 수정 | 걸린 점검 |
|---|---:|---:|---|
| 판정 결과와 다른 말 | 4/6 | 4/6 | 출력 가드 모순 → 그 문장만 뺌 |
| 엉뚱한 근거 표시 | 4/6 | 4/6 | 근거 id 검증 3, 숫자 대조 1 |
| 근거 없는 문장 | 4/6 | 4/6 | 숫자 대조·'명시 안 됨' 2, 근거 없음 거절 1, 금지 표현 1 |
| 물은 항목 빠짐 | 4/6 | 모델 필요 | 답 점검 4(장애 경로 추출형 답은 4/4 그 항목을 보임) |
| **오류 전체(24)** | **0.667** | **0.667**(18문항 기준) | |
| 오탐(CLEAN 7) | 1/7 = 0.143 | | 답 점검: "업력 3년…신청 가능해?"의 업력을 물은 항목으로 봄 |

답 점검을 끈 운영 기본값(`--no-answer-check`): 탐지 0.500(빠진 항목 0/6), 오탐 0.

**점검이 없는 오류(0 커버리지)**: 판정 가능인데 "대상이 아닙니다"(부정 방향 모순) · 범위 안 다른 구역을 가리키는 근거 표시(숫자 없음, 2문항) · 근거 표시 없이 끼어든 문장 · 근거 표시는 있지만 원문에 없는 내용(숫자 없음). 출력 가드는 근거 id가 범위 안인지만 보고 문장과 그 구역 내용이 맞는지는 대조하지 않는다.

**점검은 있지만 놓친 것**: "지원 대상에 해당합니다"(개인 판정 단정 패턴은 "신청 대상에 해당"만 봄) · "선정 절차랑 접수 기간"(심사 일정으로 읽어 '심사' 낱말로 답했다고 봄) · "지원 금액과 자부담"(답에 금액이 있으면 자부담도 답했다고 보는 느슨한 표지).

## 3. 다시 돌리기

```powershell
# Planner
uv run python tools/eval_planner.py run --out data/eval/planner/v1/runs/rule.json
$env:MODELS_CONFIG="config/models.eval_local.yaml"   # RunPod vLLM만(.env의 VLLM_BASE_URL·VLLM_MODEL = 파인튜닝 9B), OpenAI로 넘어가지 않음
uv run python tools/eval_planner.py run --router --out data/eval/planner/v1/runs/rule_llm_9b.json
uv run python tools/eval_planner.py run --router --llm-all --out data/eval/planner/v1/runs/llm_all_9b.json

# Reflection
uv run python tools/eval_reflection.py run --out data/eval/reflection/v1/runs/offline.json
uv run python tools/eval_reflection.py run --no-answer-check --out data/eval/reflection/v1/runs/offline_prod_default.json
uv run python tools/eval_reflection.py run --router --out data/eval/reflection/v1/runs/model_9b.json
```

시험: `tests/test_eval_planner.py`, `tests/test_eval_reflection.py`(가짜 라우터, 모델·네트워크 없음).
