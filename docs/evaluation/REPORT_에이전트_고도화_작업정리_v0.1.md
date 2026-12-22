# 에이전트 고도화 작업 정리 v0.1

- 날짜: 2026-11-30
- 작성: 송진명(에이전트 구체화 담당)
- 상태: **팀 검토 전**. 서비스 기본 동작은 그대로다(`NOTICE_QA_CRAG` 미설정 = v1). 단, 답변 프롬프트 v0.2(§4.2)는 v1·v2가 함께 쓰므로 머지되면 공고 질의 답변 말투가 바뀐다. **실제 모델로 확인하기 전**이다(§7).
- 브랜치: `진명/feat-crag-eval`
- 자세한 실험 보고: [`REPORT_공고질의_CRAG_v2_비교_v0.1.md`](REPORT_공고질의_CRAG_v2_비교_v0.1.md)

## 1. 한눈에

| 구분 | 한 일 | 결과 |
|---|---|---|
| 근거 품질 | 공고 질의 에이전트(`notice_qa`)에 CRAG v2 적용 | 근거 F1 0.726 → **0.806**(시험셋, 사람 판정 반영 qrels), 부트스트랩 95% 구간 +0.015 ~ +0.170 |
| 평가 체계 | v1·v2 비교 평가 도구, 공고 내용 질의 골든셋 160문항(사람 검수) | 실제 쓰임(공고 하나를 정해 두고 묻기)에 맞는 평가셋 확보 |
| 정답 신뢰도 | 검색 평가셋 사람 판정 150쌍을 qrels에 반영 | 판정 없는 쌍 198 → 123, 사람-LLM 일치도 측정 |
| 사용자 경험 | 거절할 때 질문 종류별 안내 + 공고 링크, 예·아니요 결론 먼저 | 사람 검수 피드백 반영(시험 통과, 실제 모델 확인은 남음) |
| 모델 연결 | OpenAI 추론 모델 옵션, 평가 전용 설정(OpenAI). 실험 중 쓴 Claude 연결은 OpenAI로 일원화하며 제거 | 서비스 설정(`config/models.yaml`)은 그대로 |

파일별로 무엇을 바꿨는지는 §9에 정리했다.

고도화 범위는 **하위 에이전트 하나(`notice_qa`)**다. 슈퍼바이저(`agent/orchestrator.py`)와 자격 판정(`agent/graph.py`)·법령 정의(`agent/agents/definition.py`) 에이전트는 바꾸지 않았다.

## 2. 에이전트 구조(바꾸지 않은 부분)

![에이전트 구조: 슈퍼바이저와 하위 에이전트 3개](../images/agent/agent_supervisor_overview.png)

- **판정은 규칙 평가기만 한다.** 모델은 근거 고르기·설명만 한다. 이번 작업도 이 원칙을 지켰다.
- `notice_qa`가 쓰이는 곳: 챗봇(`/chat`)의 공고 내용 질문, 공고 상세의 "이 공고에 질문하기"(둘 다 `/api/chat`). 판정 페이지·조건별 검증 탭은 에이전트를 쓰지 않는다.

## 3. CRAG v2: 근거를 모델이 읽고 고른다

코드: [`agent/agents/notice_qa.py`](../../agent/agents/notice_qa.py) · 켜는 법 `NOTICE_QA_CRAG=v2`(기본 v1)

![notice_qa CRAG v2 흐름](../images/agent/notice_qa_crag_v2.png)

그림 원본(SVG)은 `docs/images/agent/`에 같이 둔다. 고칠 때는 SVG를 고친 뒤 PNG를 다시 만든다(크롬 headless 스크린샷, 2배 해상도).

| 단계 | v1(기존) | v2.1(개선) |
|---|---|---|
| 근거 판정 | 점수 문턱(벡터 0.50 / 낱말 겹침 0.50) | 모델이 상위 청크 8개를 **한 번의 호출로** 관련·모호·무관 판정 |
| 근거 고르기 | 상위 청크 그대로 | 관련 + 모호(관련이 있을 때만), **공고마다 1개씩 먼저** 최대 6개 |
| 지식 정제 | 청크 통째로 | 질문과 겹치는 문장만 남긴다 |
| 근거 없음 | 고정 문구 | 질문 종류별 안내 + 공고 링크(§4.1) |
| 모델 장애 | — | 규칙 판정으로 내려가 서비스 유지 |

설계 결정

- **모호한 근거만으로는 답하지 않는다.** 첫 v2에서 부정 질의가 모호 경로로 답해 버려서 막았다.
- **공고 다양성 선택.** 개발셋 29문항 중 19문항에서 근거 6칸이 한 공고로 다 찼다. 공고마다 한 칸씩 먼저 채우게 바꿔 개발셋 근거 F1 0.862 → 0.875(재계산 0.890).
- **청크당 500자 유지.** 300자로 줄이면 비용 −9%였지만 근거 F1이 0.875 → 0.849로 떨어져 채택하지 않았다.

## 4. 사용자 경험 개선(사람 검수 피드백)

### 4.1 근거가 없으면 링크와 함께 "한번 확인해 보세요"

- 거절할 때 "없습니다"로 끝내지 않고, 질문 종류를 보고 어디를 보면 되는지 한 문장 + 공고 원문 링크를 준다(`abstain_topic`, `abstain_guide`).
- 종류: 제출서류(K-Startup은 "공고 페이지의 '제출서류' 항목이나 첨부 공고문"), 비용·금액, 선정·평가, 신청 자격, 횟수·인원·시간, 기간·일정, 문의처.
- 공고를 지목하고 물으면 **그 공고 링크 하나만** 보여 준다(전에는 검색에서 가까웠던 다른 공고가 섞였다).
- **근거가 있으면 안내 문구 없이 원래대로 답한다**(시험으로 고정).

예시

> 이 내용은 저희가 모은 공고 데이터에서는 확인되지 않았습니다. K-Startup 공고는 제출서류가 공고 페이지의 '제출서류' 항목이나 첨부 공고문에 나와 있는 경우가 많습니다. 아래 공고 원문에서 한번 확인해 보세요.
> 「공고명」 https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do?…

### 4.2 예·아니요 질문은 결론 먼저(답변 프롬프트 v0.2)

- "~해도 돼?", "~할 수 있어?" 질문은 첫 마디를 "네," / "아니요,"로 시작하고 바로 근거 조건을 말한다. 예: "아니요, 지원 대상은 시흥시에 소재한 중소기업입니다."
- 원문만으로 가릴 수 없으면 "공고 내용만으로는 단정하기 어렵습니다."로 시작한다.
- 묻는 것만 1~4문장으로 답한다(검수 메모 "질문에 관련된 내용만").
- **공고에 적힌 조건을 알려 주는 것**이고 선정을 보장하지 않으므로 "선정됩니다·확실히·무조건"은 계속 막는다(판정은 규칙 평가기 원칙).

### 4.3 하지 않기로 한 것: K-Startup 사이트 실시간 읽기

- K-Startup API에는 제출서류 칸이 없다(모집 중 177건 중 API 글에 서류 언급 15건). 공고 페이지에는 적혀 있다.
- `robots.txt`가 `/bizpbanc-ongoing.do`(공고)·`/afile*/`(첨부)와 공지·뉴스·FAQ 등 콘텐츠 페이지를 금지한다. 우리 링크(`/web/contents/bizpbanc-ongoing.do`)는 글자상 규칙에 걸리지 않지만 공고 페이지를 막으려는 의도로 판단했다. 기초 설계서도 HTML 크롤링 수집을 제외 범위로 둔다.
- 그래서 사이트를 읽지 않고 링크 안내(§4.1)로 대신했다. 대안 후보: 사용자가 공고문을 올리면 그 파일을 근거로 쓰기, 공식 API·이용 허락 확인.

## 5. 평가 체계

### 5.1 CRAG 비교 평가 도구

- [`tools/eval_crag.py`](../../tools/eval_crag.py): 고정 시드 층화 분할(개발 29 · 시험 19), 근거 F1(엄격 포함)·거절 F1·지연·토큰·비용.
- 결과(시험셋, 사람 판정 반영 qrels)

| 지표 | v1 | v2 | v2.1 |
|---|---:|---:|---:|
| 근거 F1 | 0.726 | 0.769 | **0.806** |
| 근거 F1(엄격) | 0.509 | 0.645 | 0.619 |
| 거절 F1 | 0.500 | 0.857 | 0.857 |
| 지연 p50 | 0.05초 | 2.2초 | 2.0초 |
| 비용 / 1천 질문(Opus 5.5) | $0.09 | $22.9 | $22.4 |

- 부트스트랩(3,000회): 근거 F1 +0.080(95% 구간 +0.015 ~ +0.170), 엄격 +0.110(+0.034 ~ +0.206). 거절은 −0.333 ~ +1.0으로 판단 불가(부정 질의 3개).

### 5.2 검색 평가셋 정답에 사람 판정 반영

- 블라인드 150쌍 사람 판정(2점 82 · 1점 15 · 0점 53, 메모 15)을 `data/eval/retrieval/v1/human_sheet.csv`에 넣고 qrels를 다시 만들었다.
- 사람 vs LLM(LLM 두 번이 같은 75쌍): 정확 일치 0.63, 카파 0.44(선형 가중 0.60, 제곱 가중 0.73), 관련/무관 두 갈래 0.91.
- 참고 프로젝트(S-Brain) 기준(정확 일치 ≥0.70 · 가중 카파 ≥0.60 · 0↔2 ≤3%)에는 정확 일치가 못 미친다. 원인은 관련도 1·2 경계: 판정 프롬프트가 "여러 지원 중 하나면 1점"으로 정해 사람과 반대였고, 두 개념을 묶은 질의("글로벌 진출 해외 법인 설립" 등)에서 사람·LLM 모두 흔들렸다. 기준안 v1.1을 정리해 두었다(재판정은 다음 단계).

### 5.3 공고 내용 질의 골든셋 v1(새로 만듦)

- 위치: `data/eval/notice_qa/v1/` · 도구: [`tools/build_notice_qa_set.py`](../../tools/build_notice_qa_set.py)(select → draft → sheet → merge)
- 모집 중 공고 40개(K-Startup 15 · 기업마당 첨부 있음 13 · 첨부 없음 12, 시드 고정) × (답 있는 질문 3 + 답 없는 질문 1) = **160문항**
- 초안은 Claude가 공고 청크만 보고 만들었다($1.00). 근거는 청크 ID, 인용문이 원문에 글자 그대로 있는지 자동 검사(160개 통과).
- **사람 검수 완료**: 통과 153 · 수정 7. 판정 기준은 원문 사이트가 아니라 **에이전트가 보는 데이터(청크)**. 수정 답은 `answer_final`에 들어간다.
- 쓰임: 공고를 지목하고 내용을 묻는 실제 사용 방식 그대로, 근거 청크·거절·답변 말투를 잰다.
- 채점 도구: [`tools/eval_notice_qa.py`](../../tools/eval_notice_qa.py). 주 지표는 **근거 적중률**(답변에 넘긴 근거 청크에 정답 청크가 있는 비율). 이를 위해 `notice_qa`의 `done` 이벤트에 `context`(답변에 넘긴 근거 청크 ID) 칸을 더했다(다른 칸은 그대로).
- 모델 없는 v1 기준선(BM25, `runs/v1_rule.json`): 검색 적중률 0.867인데 근거 적중률 0.275, **답 있는 질문의 72%를 잘못 거절**, 답 없는 질문 올바른 거절 0.80, 거절 F1 0.405. 정답 청크는 검색되지만 v1 규칙 판정(낱말 겹침 50%)이 대화체 질문에서 대부분 버린다. v2(모델 판정)는 이 부분을 겨냥한다.

### 5.4 슈퍼바이저 라우팅 평가(새로 만듦, 사람 검수 완료: 90문항 모두 맞음)

- 위치: `data/eval/routing/v1/`(데이터 카드 포함) · 도구: [`tools/eval_routing.py`](../../tools/eval_routing.py)(run·sheet·merge)
- 90문항(범위 안 83 · 잡담·범위 밖 7), 질문마다 상황(공고 지목, 조건 입력)과 정답 에이전트 순서. 서비스와 같은 순서(입력 차단 → 규칙 → 모델 분류 또는 기본값)로 판단한다.
- 규칙만(모델 없음) 결과: **정확도 0.711**, 첫 에이전트 0.771, 규칙이 직접 정한 비율 0.880.
- 가장 큰 문제: **공고를 지목한 내용 질문 14개 중 10개가 자격 판정으로 감**("뭘 준비해야 돼?", "자부담 있어?", "이 공고 요약해줘"). 공고 상세의 질문 상자는 에이전트를 직접 지정해 영향이 없고, 챗봇에서 공고 ID를 넣고 자동 모드로 물을 때 생긴다.
- 그 밖: 용어 뜻 질문의 말투("뜻 알려줘"), 두 가지를 같이 묻는 질문, 잡담도 자격 판정으로 감.
- 다음: 모델 분류(애매한 것만 / 전부)와 비교 → 규칙 보완(공고 지목 + 판정 키워드 없음 → 공고 질의 등).

## 6. 모델 연결(실험·평가용)

| 파일 | 내용 |
|---|---|
| [`agent/llm/providers.py`](../../agent/llm/providers.py) | `OpenAICompatProvider`에 추론 모델 옵션(`reasoning`: temperature 없이 `max_completion_tokens`·`reasoning_effort`, 팀 도구들과 같은 방식). 기본값은 기존 요청 그대로 |
| [`agent/llm/router.py`](../../agent/llm/router.py) | OpenAI 설정에 기본 주소·모델·추론 옵션 읽기 |
| [`config/models.eval.yaml`](../../config/models.eval.yaml) | **평가 기본**: OpenAI(gpt-6-luna·text-embedding-3-small). 파일은 그대로 두고 환경변수 값만 바꾸면 로컬 LLM으로 바뀐다(`EVAL_LLM_BASE_URL`·`EVAL_LLM_MODEL`·`EVAL_LLM_API_KEY`·`EVAL_LLM_REASONING=0`·`EVAL_LLM_DATA_POLICY=self_hosted`, 임베딩은 `EVAL_EMBED_*`) |

- **OpenAI로 일원화(2026-11-30).** OpenAI 지출 한도 동안 Claude(`AnthropicProvider`, `config/models.eval_claude.yaml`)로 실험했고, 이후 팀이 쓰는 GPT만 쓰기로 해서 Claude 연결 코드와 설정은 지웠다. 그때 낸 결과(`data/eval/crag/*_claude_*.json`, 골든셋 초안)는 기록으로 남긴다.
- 외부 모델은 설명(answer) 역할에 쓰지 않는다. 로컬 시험에서만 `LLM_ALLOW_EXTERNAL_ANSWER=1`로 허용(11-28 결정).
- 서비스 설정(`config/models.yaml`, 자체 Qwen/vLLM 예정)은 바꾸지 않았다.

## 7. 확인한 것과 남은 것

확인한 것

- 시험: `tests/test_notice_qa_crag.py` 12개(CRAG v2, 거절 안내, 근거 있으면 안내 없음, 평가 도구 2종) 포함 관련 시험 통과. 전체 484개 중 오류 1개(`test_condition_llm_norm_v2_runner`)는 main에도 있는 기존 문제.
- OpenAI 설정이 보내는 요청 형식을 가짜 서버로 확인(`gpt-6-luna`, `reasoning_effort=low`, `max_completion_tokens=8000`; 기존 vLLM은 `temperature`·`max_tokens` 그대로).

남은 것(OpenAI 한도가 풀리면)

1. 답변 프롬프트 v0.2 실제 확인: 수정 7문항 + 예·아니요 질문에서 결론이 먼저 나오는지, 거절이 링크 안내형인지. **확인 전에는 머지하지 않는 것이 안전하다.**
2. 골든셋 160문항으로 v1·v2 비교(근거 청크 적중, 거절 F1, 비용). Anthropic 크레딧 소진으로 앞선 "답 없는 질문 40개" 실행은 모델 판정이 아니었을 수 있어 다시 잰다.
3. 검색 평가셋 판정 기준 v1.1로 재판정(팀 결정 필요: 목적은 같고 수단이 다른 경우, 묶은 질의).

다음 고도화 후보

- 슈퍼바이저 라우팅 평가(질문 → 올바른 에이전트 정확도)
- reflect 강화(인용이 근거에 없으면 다시 생성)
- 애매한 근거 판정만 2~3번 물어 다수결(참고 프로젝트 방식), 판정 전용 소형 모델로 비용 절감

## 8. 다시 돌리는 법

```powershell
# CRAG 비교(OpenAI)
$env:MODELS_CONFIG="config/models.eval.yaml"
uv run python tools/eval_crag.py run --crag v1 --split test --out data/eval/crag/v1_gpt_test.json
uv run python tools/eval_crag.py run --crag v2 --split test --out data/eval/crag/v2_gpt_test.json
uv run python tools/eval_crag.py compare data/eval/crag/v1_gpt_test.json data/eval/crag/v2_gpt_test.json

# 검색 평가셋 정답 다시 만들기(사람 판정 반영, 모델 호출 없음)
uv run python tools/retrieval_eval.py qrels

# 공고 내용 질의 골든셋 채점(OpenAI). 설명까지 재려면 $env:LLM_ALLOW_EXTERNAL_ANSWER="1"(로컬 시험 전용)
uv run python tools/eval_notice_qa.py run --crag v1 --out data/eval/notice_qa/v1/runs/v1_gpt.json
uv run python tools/eval_notice_qa.py run --crag v2 --out data/eval/notice_qa/v1/runs/v2_gpt.json
uv run python tools/eval_notice_qa.py compare data/eval/notice_qa/v1/runs/v1_rule.json data/eval/notice_qa/v1/runs/v1_gpt.json data/eval/notice_qa/v1/runs/v2_gpt.json

# 공고 내용 질의 골든셋: 검수 엑셀 반영
uv run --with openpyxl python tools/build_notice_qa_set.py merge --xlsx <검수 엑셀 경로>

# 시험
uv run python -m unittest tests.test_notice_qa_crag tests.test_orchestration tests.test_agent
```

## 9. 수정한 부분(파일별)

기준: main `cfd856d`(PR #117 머지) 대비.

### 9.1 기존 파일을 고친 것

**[`agent/agents/notice_qa.py`](../../agent/agents/notice_qa.py)** (공고 질의 에이전트)

| 위치 | 전 | 후 |
|---|---|---|
| `QA_SYSTEM`(답변 프롬프트) | 3~6문장, "신청 가능합니다" 등 확정 표현 금지, 원문에 없으면 "확인하지 못했습니다" | 예·아니요 질문은 "네,"/"아니요,"로 시작 + 근거 조건, 묻는 것만 1~4문장, 없는 부분은 "공고 원문에서 한번 확인해 보세요". 결과 보장 표현(선정됩니다·확실히·무조건)은 계속 금지 |
| `PROMPT_VERSION` | `notice-qa-v0.1` | `notice-qa-v0.2` |
| `build_notice_qa(...)` | 인자 4개, 그래프 하나 | `crag` 인자 추가(없으면 환경변수 `NOTICE_QA_CRAG`, 기본 `v1`). `v1`이면 기존 그래프 그대로, `v2`면 CRAG v2 그래프. 그 밖의 값은 `ValueError` |
| `QAState` | — | `ambiguous`(모호 청크), `grade_method`(llm/rule) 칸 추가 |
| `n_answer` | 청크 원문 | 지식 정제된 문장(`strip`)이 있으면 그것을 근거로 넘김 |
| `n_finalize`(`done` 이벤트) | outcome·cited·notice_ids 등 | `context`(답변에 넘긴 근거 청크 ID) 칸 추가. 평가·관측용이고 다른 칸은 그대로 |
| 새 상수·함수 | — | `GRADE_TOP=8`, `GRADE_TEXT=500`, `STRIP_MAX=6`, `GRADE_SYSTEM`(근거 판정 프롬프트), `GradeItem`·`GradeOut`(판정 출력 형식), `refine_strips`(문장 정제), `ABSTAIN_TOPICS`·`ABSTAIN_GUIDE`·`abstain_topic`·`abstain_guide`(거절 안내) |
| 새 노드(v2 전용) | — | `n_grade_v2`(모델 판정, 실패 시 규칙 판정), `n_use_ambiguous`, `n_refine`, `n_abstain_v2`(질문 종류별 안내 + 링크, 지목 공고 우선), `after_grade_v2`(분기), `_merge`·`_diverse`(공고마다 1개씩 고르기) |
| v1 노드 | — | **바꾸지 않음**(`n_grade`, `n_abstain`, `after_grade`). 비교 기준으로 둔다 |

**[`agent/llm/providers.py`](../../agent/llm/providers.py)** (모델 연결)

| 위치 | 전 | 후 |
|---|---|---|
| `OpenAICompatProvider.__init__` | `temperature`, `max_tokens` | `reasoning`, `reasoning_effort` 인자 추가(기본 꺼짐) |
| `OpenAICompatProvider._create` | 늘 `temperature`·`max_tokens`로 요청 | `reasoning=True`면 `max_completion_tokens`·`reasoning_effort`로 요청(gpt-6-luna 등 추론 모델). 꺼져 있으면 예전과 같음 |

**[`agent/llm/router.py`](../../agent/llm/router.py)** (설정 읽기)

| 위치 | 전 | 후 |
|---|---|---|
| `load_router` openai_compat | 주소·모델을 환경변수에서만 읽음 | 환경변수가 없으면 설정 파일의 `base_url`·`model` 기본값을 씀. `reasoning: true`면 추론 모델 옵션(`max_tokens`, `reasoning_effort`/`reasoning_effort_env`) 전달 |

**데이터 정답**

| 파일 | 전 | 후 |
|---|---|---|
| `data/eval/retrieval/v1/human_sheet.csv` | label·memo 빈칸 | 사람 판정 150쌍(PR #117에서 머지) |
| `data/eval/retrieval/v1/qrels.jsonl`, `qrels_stats.json` | LLM 판정만(사람 0) | 사람 판정 150쌍 반영(human 150 · llm_agree 1,335 · unresolved 123) |

### 9.2 새로 만든 파일

| 파일 | 내용 |
|---|---|
| `config/models.eval.yaml` | 평가 전용 모델 설정(기본 OpenAI, 환경변수 값만 바꾸면 로컬 LLM·로컬 임베딩) |
| `tools/eval_crag.py` | v1·v2 비교 평가(분할, 근거·거절 F1, 비용) |
| `tools/build_notice_qa_set.py` | 공고 질의 골든셋 만들기(select·draft·sheet·merge) |
| `tools/eval_notice_qa.py` | 공고 질의 골든셋 채점(근거 적중률·잘못 거절·올바른 거절·결론 먼저·비용) |
| `tools/eval_routing.py` | 슈퍼바이저 라우팅 평가(규칙·모델 분류 정확도, 검수 시트·반영) |
| `data/eval/routing/v1/` | 라우팅 평가셋 90문항(사람 검수 완료) + 규칙 결과 + 데이터 카드 |
| `tests/test_notice_qa_crag.py` | 시험 12개 |
| `data/eval/crag/` | 비교 실행 결과(개발·시험, v1·v2·v2b·v2c·300자 시험) |
| `data/eval/notice_qa/v1/` | 공고 질의 골든셋 160문항 + 데이터 카드(README) |
| `docs/evaluation/REPORT_공고질의_CRAG_v2_비교_v0.1.md` | CRAG 실험 보고 |
| `docs/evaluation/REPORT_에이전트_고도화_작업정리_v0.1.md` | 이 문서 |
| `docs/images/agent/*.svg`, `*.png` | 이 문서의 그림 2개(원본 SVG + PNG) |

### 9.3 바꾸지 않은 것

- `agent/orchestrator.py`(슈퍼바이저), `agent/graph.py`(자격 판정), `agent/agents/definition.py`(법령 정의), `agent/rag/`(검색)
- `api/`, `web/`(화면·API)
- `config/models.yaml`(서비스 모델 설정), DB(Aura·Supabase) 데이터
