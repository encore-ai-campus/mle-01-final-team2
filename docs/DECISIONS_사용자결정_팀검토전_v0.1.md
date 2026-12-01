# 팀 대신 먼저 정한 것 모음 (팀 검토 전) v0.1

- 작성일: 2026-11-29
- 범위: 2026-11-28~29 주말에 팀이 정해야 했지만 사용자가 먼저 정한 것, 그리고 그동안 코드가 쓰는 임시 기본값
- 원 문서: 각 항목의 자세한 영향·숫자는 [`REVIEW_팀검토_주말임시결정과_남은결정_v0.1.md`](REVIEW_팀검토_주말임시결정과_남은결정_v0.1.md)에 있다. 이 문서는 한곳에서 훑고 팀이 "결정" 칸을 채우도록 모은 것이다.

## 읽는 법

- **사용자 결정**: 사용자가 고른 것이다. 표기는 "사용자 결정(2026-11-28, 팀 검토 전)".
- **임시 기본값**: 사용자가 고르지 않았고, 코드가 돌아가도록 둔 값이다. 팀이 정하면 바꾼다.
- **팀 결정** 칸: 회의에서 "유지 / 바꿈(무엇으로)"을 적는다. 바꾸면 "되돌리는 법"을 따른다.

## 1. 한눈에 보기

| ID | 무엇 | 종류 | 판정 변화 | 팀 결정 |
|---|---|---|---|---|
| U-1 | 개발용 정답 v1.1을 서비스 판정·그래프에 연결 | 사용자 결정 | **있음** | |
| U-2 | 검수 요건·조건을 Aura에 적재 | 사용자 결정 | U-1과 같음 | |
| U-3 | 논리 트리의 중복 조건은 한 번만 | 사용자 결정 | 없음 | |
| U-4 | 개념 없는 조건 표시(`about_pending`)·점검 V9b | 사용자 결정 | 없음 | |
| U-5 | 업종 개념은 데이터에 나온 값만(14개) | 사용자 결정 | 없음 | |
| U-6 | 인증 개념 `기업부설연구소` 추가 | 사용자 결정 | 없음 | |
| U-7 | 기업 유형 조건을 개념에 잇기 | 사용자 결정 | 없음 | |
| U-8 | 별칭 사전 규칙(추측 일치 안 함) | 사용자 결정 | 없음 | |
| U-9 | 업종·인증 개념과 ABOUT을 Aura에 반영 | 사용자 결정 | 없음 | |
| U-10 | 로컬 시험에서 외부 모델(gpt-6-luna) 허용 | 사용자 결정 | 없음(설명 문장만) | |
| X-1 | 판정 표기 문구는 코드 문구 유지 | 사용자 결정 | 없음 | |
| X-2 | soft 조건 불충족 = 확인 필요 | 사용자 결정 | 없음(지금 동작 유지) | |
| X-3 | 수집 지연 경고 48시간 | 사용자 결정 | 없음(경고만) | |
| X-4 | 챗봇 이벤트·요청 이름은 코드 유지, 명세를 고침 | 사용자 결정 | 없음 | |
| X-5 | `evaluation_id`는 저장 없는 결정적 ID + 30분 캐시 | 사용자 결정 | 없음 | |
| X-6 | Supabase 시스템 표 정의(SQL) | 사용자 결정 | 없음(2026-11-30 Supabase 적용) | |
| DEP-1 | 배포는 2026-11-30 AWS, 평가 자동화는 로컬 MLflow → DagsHub 검토 | 사용자 결정 | 없음 | |
| DEP-2 | API 자동 배포는 GitHub OIDC + SSM Run Command(키 저장 없음, SSH 없음). 처음에는 수동 실행만, `/health` 실패 시 앞 이미지로 되돌림 | 사용자 결정(2026-11-30) | 없음(설정 전에는 배포하지 않음) | `GUIDE_배포점검` §6-1, `deploy/aws/iam/` |
| DATA-1 | 다시 수집할 때 사라진 기업마당 공고를 CLOSED로 이어 둔다 | 사용자 결정(2026-11-29) | 없음(정답 30건 유지) | |
| DATA-3 | 매일 05:30(KST) 서버에서 수집→정리→마감 공고 분리→Aura·Supabase 적재를 자동으로 돌린다. 검증 실패면 어제 데이터 유지. Aura는 새로·바뀐 것만 쓰고(지우지 않음) 사람 승인 단계를 자동화로 바꾼다 | 사용자 결정(2026-11-30) | Aura 쓰기가 사람 승인 없이 일어난다(F-4 "주 1회 수동"을 바꿈) | `GUIDE_배포점검` §9, `tools/pipeline/` |
| DATA-4 | 첨부를 kordoc(MIT)으로 읽고(표 보존·배포용 제외) 이미지·스캔 PDF를 kordoc OCR로 읽는다. 매일 파이프라인이 벡터 색인을 OpenAI 임베딩(text-embedding-3-small·512)으로 다시 만들고 운영 검색이 BM25+벡터가 된다 | 사용자 결정(2026-11-30) | 검색어가 임베딩을 위해 OpenAI로 간다(입력 가드가 식별 정보를 먼저 막음). 자체 임베딩 모델(ADR-1)로 바꾸면 주소만 바꾼다 | `GUIDE_배포점검` §9, `tools/kordoc_extract.py`. 검색 평가(같은 원본, 보강 qrels v1.1): rrf nDCG@10 0.648→0.671, 검수 큐 오탐 116→73, CRAG 답변 단계는 차이 없음(`data/eval/compare_attachments_builtin_kordoc_20261130.json`) |
| OBS-1 | LLM 관측을 Langfuse Cloud(무료 Hobby, 일본 리전)로 보낸다. 판정·대화 요청만, 메타데이터만, 월 40,000·일 1,500 단위 상한 | 사용자 결정(2026-11-30) | 요청 메타데이터(공고 ID·건수·토큰 수)가 외부로 간다. 원문·조건 값은 보내지 않음 | `GUIDE_배포점검` §10, `agent/observability.py` |
| R-1 | 오류 제보를 먼저 만들고 받을 곳은 임시로 서버 로컬 파일 | 사용자 결정(2026-11-29) | 없음 | **팀 결정 뒤 수정 필요** |
| EVAL-1 | 조건 추출 평가를 엄격(공식)·쉬운(필드 있음, 참고) 두 가지로 낸다 | 사용자 결정(2026-11-30) | 없음(공식 점수 그대로) | 결정 기록 `DECISIONS_조건정답_v1.2…` D10·T10 |
| EVAL-3 | 검수 큐 규칙 후보: 서류 이름(등록증·확인서·인증서)은 인증 조건으로 잡지 않고, 기업 규모 낱말 앞의 근거 법령("…법에 따른")을 조건 문구에 넣는다 | 사용자 결정(2026-12-01) | 없음(검수 큐 후보만, 서비스 판정 그래프는 다시 만들 때 반영) | `tools/graphrag/extract_req.py`. 개발용 정답 30건 큐 후보 F1 0.062→0.110 |
| EVAL-4 | 검색 섞기(RRF k=60·1:1)는 그대로 둔다. 가중치·k 72가지와 로컬 재정렬 모델(bge-reranker-base)을 쟀지만 nDCG@10 +0.013 이하(질의 40개 흔들림 안)이고 재정렬은 질의당 6초가 더 든다 | 사용자 결정(2026-12-01) | 없음 | `data/eval/retrieval/v1_1/tuning_20261201.json` |
| EVAL-5 | CRAG 근거 판정은 한 번(`NOTICE_QA_GRADE_VOTES=1`) 그대로. 두 번 받아 합치는 설정은 토큰 2배에 거절 흔들림이 줄지 않아 실험용으로만 둔다. CRAG 평가는 `CRAG_REPEAT=3`으로 세 번 돌려 평균·편차를 본다 | 사용자 결정(2026-12-01) | 없음 | GUIDE_도구 §6-1. 1번×3: 거절 F1 0.880(sd 0.007), 2번×3: 0.897(sd 0.031) |
| EVAL-6 | 검수 큐 규칙 후보에 사업 형태(예비창업자·협동조합류·소셜벤처기업, "(예비)" 목록, "중소ㆍ중견기업" 묶음)·업종("…분야 사업을 영위"·"중점분야:"·목록 줄)·지역 소재 문구("칠곡군 내 사업장")·거주지(RESIDENCE)를 더하고, 지역 값은 정식 이름(경남→경상남도)으로 낸다. 사회적기업·마을기업·자활기업(예비 포함)은 설계서 O-07대로 인증으로 둔다(→ EVAL-12에서 기업 형태로 바뀜). 큐→평가 변환은 같은 위치·값 중복을 한 번만 세고 가운뎃점·낫표·띄어쓰기 차이를 같은 글자로 본다 | 사용자 결정(2026-12-01) | 없음(검수 큐 후보만) | `tools/graphrag/extract_req.py`, `tools/condition_baseline_v11.py`. 큐 후보 F1 0.110→0.309. 남은 표기·근거 범위 문제는 결정 시트 `docs/MEETING_조건추출_채점규칙_결정시트_2026-12-01.md` |
| EVAL-7 | MLflow 기록을 DagsHub(`mle-01-final-team2` 저장소, 공개)로 옮긴다. 지표·param·공고 ID·질의 ID만 있고 원문·연락처·답변 문장은 없다. 로컬 기록은 지우지 않는다 | 사용자 결정(2026-12-01) | 없음 | `tools/mlflow_migrate.py`. 주소·계정은 `.env`의 DAGS_HUB_* |
| EVAL-8 | 답변까지 포함한 CRAG 평가 묶음(`crag_answer`)을 둔다. 설명 모델은 평가에서만 외부 gpt를 쓰고, 답이 근거에 맞는지는 같은 모델 채점 대신 코드로 센다(인용 비율·인용 공고 관련도·숫자 근거·결과 보장 표현) | 사용자 결정(2026-12-01) | 없음(평가 도구만) | `tools/eval_crag.py` answer_score. 3회 평균: 답함 78.5%, 근거 표시 문장 54.1%, 인용 공고 관련 86.5%, 숫자 근거 98.4%, 보장 표현 0 |
| EVAL-9 | 근거 표시 개선: 설명 지시문 notice-qa-v0.3은 결론 문장("네,"·"아니요,")까지 공고 내용을 말한 모든 문장에 [id]를 붙이고, 근거가 둘이면 [id1][id2]로 잇게 한다. 문장 끊기는 인용 표시([id#…]) 뒤에서만 끊고 공고명 속 「[부산] …」 대괄호 뒤에서는 끊지 않는다(서비스 실시간 문장 검사와 평가 둘 다). 평가는 마지막 안내 문장과 "…공고 원문에서 한번 확인해 보세요" 안내를 문장 수에서 뺀다 | 사용자 결정(2026-12-01) | 설명 문장 모양(인용이 더 자주 붙음). 판정·거절 흐름은 그대로 | `agent/agents/notice_qa.py`, `agent/guards.py` split_sentences, `tools/eval_crag.py`. 고친 잣대로 다시 센 근거 표시 문장: v0.2 62.7%(1회) → v0.3 77.3%(3회, sd 0.023). 인용 공고 관련 87.0%, 숫자 근거 100%, 보장 표현 0, 부정 질의 답함 0. EVAL-8의 54.1%는 공고명 대괄호에서 문장이 잘려 낮게 나온 값 |
| EVAL-10 | 조건 추출 채점 규칙 결정 시트 반영: 1-1 ①+③(정답 v1.2 지역 현재 이름 N4, 평가 때 지역은 개념 ID로 비교 `tools/region_canon.py`), 1-3 ①(지역 이름 없는 "도내·관내·사업장을 둔"은 소관 기관 지역, `extract_req.home_region`), 3-1 ①(정답 v1.2 유형·인증 근거 끝 괄호 단서 빼기 S4), 3-2 ①·2-1·2-2 유지, 3-3 ①(근거 위치만 다른 일치를 보조 지표로 함께 냄). 1-2는 EVAL-12 | 사용자 결정(2026-12-01) | 정답 v1.2·v1.3 조건 4개 근거·값(정책 1.2.0 점수 다시 잼). 검수 큐 규칙 후보에 소관 지역 조건 | 결정 시트 §5. 큐 후보 F1(정책 1.1.0) 0.353 → 0.372 |
| EVAL-11 | G-1 조건부 soft: 본문 검수 전 K-Startup API 업력 불충족은 자격 문구·본문 업력 문구가 선택지와 어긋날 때만 '확인 필요'(선택지에 없는 예비창업자 허용, 하한, 선택지보다 긴 상한). 나머지는 hard('불가') | 사용자 결정(2026-12-01) | `RuleOptions.g1_kstartup_age_unreviewed` 기본 soft → conditional. K-Startup 3,833개 중 162개가 soft | 보고서 §3-6. 판정 정확도 0.807(전부 soft)·0.874(hard) → 0.894, 잘못된 '불가' 498건 |
| EVAL-12 | (EVAL-13으로 바뀜) 결정 시트 1-2 ②: 사회적기업·예비사회적기업·마을기업·예비마을기업·자활기업은 인증(CERTIFICATION)이 아니라 기업 형태(BUSINESS_TYPE)로 둔다. 정답 표기와 같고, 판정은 '기업 형태' 입력(`business_types`)으로 묻는다 | 사용자 결정(2026-12-01) | 없음(코드·정답·웹이 이미 ②). 설계서 §4.3 분류 원칙·§4.5 표, 검토목록 B-7에 예외를 적었다 | 결정 시트 §5 비교: ①·② 점수 같음(F1 0.372). 그래프 개념도 `APPLICANT_TYPE:사회적기업`·`마을기업`·`자활기업`으로 옮겨 Aura에 다시 올렸다(적재 기록 §13) |
| EVAL-13 | 결정 시트 1-2 ①: 사회적기업·예비사회적기업·마을기업·예비마을기업·자활기업은 인증(CERTIFICATION)이다(EVAL-12를 같은 날 바꿈). 지정·인정을 받아야 성립하는 지위라 설계서 O-07·검토목록 B-7 원칙 그대로다. 팀원끼리 처음 정한 안이고 평가용 20건 정답(PR #148)과 같다. 섞인 목록("(예비)사회적기업, (사회적)협동조합")도 인증으로 본다 | 사용자 결정(2026-12-01, 팀 검토 전) | 정답 v1.2·v1.3 조건 7개 필드(N5). 규칙 v4·검수 큐 규칙 후보·정답 → 판정기 변환이 인증으로 냄. 웹 '보유 인증' 칸으로 이동(예전 '기업 형태' 저장값도 인증으로 읽음). 그래프 개념 `CERTIFICATION:*`로 되돌림 | `tools/graphrag/social_economy.py`. 규칙 v4 F1 그대로(0.431), 판정 정확도 그대로(0.894). Aura 재적재는 따로 승인 |
| EVAL-2 | SQL 대 온톨로지 비교에 독립 정답(행정표준코드 자리 규칙) 대비 정확도·F1·카파를 더한다(강사 피드백 2026-11-30) | 사용자 결정(2026-11-30) | 없음(측정만) | `BASELINE_SQL_벡터RAG…` §7, `tools/graphrag/compare_accuracy.py` |
| DATA-2 | 은 라벨 2차 100건(정성 요건·신청자 유형 많은 공고 우선)과 합성 변형 11건을 학습 비교용으로 만든다 | 사용자 결정(2026-11-30) | 없음(기본 학습 묶음 그대로, 비교 파일만) | 결정 기록 `DECISIONS_조건정답_v1.2…` D11·T11·T12 |
| T-1 | 입력 가드 반복 차단: 10분에 3번 | 임시 기본값 | 없음 | |
| M-1 | 입력 구간 경계(API-9) | 임시 기본값 | 없음 | |
| M-3 | 출처 이용 조건 주소 | 임시 기본값 | 없음 | |
| M-9 | 검수 큐 후보 모양·검수 순서 | 임시 기본값 | 없음(검수 반영 0건) | |
| Q-1~Q-7 | 요건 검수 큐 운영 | 임시 기본값 | 없음(검수 반영 0건) | |
| L-1~L-3 | 로그인·관리자 지정 | 임시 기본값 | 없음 | |

M-2(수집 지연 한도)와 API-2(판정 결과 보관)는 따로 정하지 않고 X-3·X-5로 정했다.

## 2. 사용자 결정 (2026-11-28, 팀 검토 전)

### 2-1. 데이터·그래프 (U-1~U-9)

| ID | 결정 | 반영 위치 | 되돌리는 법 | 팀 결정 |
|---|---|---|---|---|
| U-1 | `gold_bridge`가 개발용 정답 v1.1 최종 30건(조건 116개)을 읽는다. 9,000쌍 중 NOT_ELIGIBLE → NEEDS_CHECK 768쌍(예비창업자 516쌍), NEEDS_CHECK → NOT_ELIGIBLE 138쌍, ELIGIBLE 0건. 개발 정답이 서비스 검수보다 앞선다(Q-4) | `tools/graphrag/gold_bridge.py`, `data/eval/gold_v11_impact.json`, PR #57 | `GOLD_ROOT`를 되돌리고 `build.py export` → `sync_graph_neo4j.py --apply --prune` | |
| U-2 | 검수 요건 39개·조건 113개를 공용 Aura에 더함(지우기 없음). 노드 30,678 → 30,830 | `docs/LOAD_Neo4j_적재기록_v0.1.md` §11, PR #58 | U-1을 되돌린 파일로 `--apply --prune`(스냅숏은 로컬 전용) | |
| U-3 | 공고 118182처럼 두 갈래가 같은 조건을 가리키면 조건 노드·`HAS_CONDITION`은 하나만 | 그래프 내보내기 | 내보내기 코드의 중복 제거를 뺀다 | |
| U-4 | 개념형 조건인데 개념에 못 이은 값이 있으면 `about_pending=true`. 점검 V9는 표시 없는 조건만(0), V9b는 표시한 조건(10) | `tools/check_graph_neo4j.py`, `docs/submission/ontology/schema.cypher` | V9를 예전 정의로 되돌리고 속성을 지운다 | |
| U-5 | 업종 개념 14개만(KSIC 대분류 C·M + 공고식 묶음 12개). KSIC 21개 전부, 묶음 → KSIC 연결은 안 만듦 | `data/ref/concept_aliases_v0.1.json`, `tools/graphrag/concepts_laws.py` | 개념을 빼고 다시 내보내 `--apply --prune` | |
| U-6 | `CERTIFICATION:기업부설연구소` 추가(발급형 지위는 인증, B-7) | `tools/graphrag/concepts_laws.py` | 개념을 빼고 다시 내보낸다 | |
| U-7 | 기업 유형 조건 32개 중 24개, 지역 `NOT_IN` 1개를 기존 개념에 `ABOUT`으로 이음. 개념 없는 기업 유형 8개는 남김(G-5) | 그래프 내보내기 | ABOUT 연결을 빼고 다시 내보낸다 | |
| U-8 | 별칭 비교는 NFKC·공백·가운뎃점 변이만. 부분 일치·접미사 떼기 안 함. 일반 단어(등록증·인증 등)는 개념에 안 이음 | `data/ref/concept_aliases_v0.1.json` | 사전 규칙을 고친다 | |
| U-9 | 개념 15개, ABOUT 46개를 Aura에 더함. 노드 30,830 → 30,845 | `docs/LOAD_Neo4j_적재기록_v0.1.md` §12 | U-5~U-8을 되돌린 파일로 `--apply --prune` | |

팀이 따로 볼 것: U-1의 예비창업자 516쌍은 D-4(예비창업자 업력 해석)를 정하면 바뀐다. U-5는 KSIC 원문 대조, U-6은 법률 원문 수집(F-6), U-8은 `사회적협동조합`을 `협동조합`과 나눌지가 남았다.

### 2-2. 모델 사용 (U-10)

| ID | 결정 | 반영 위치 | 되돌리는 법 | 팀 결정 |
|---|---|---|---|---|
| U-10 | RunPod vLLM 전까지 로컬 docker는 LLM 게이트웨이가 외부 모델 gpt-6-luna(설명)·text-embedding-3-small(검색)을 부른다. `VLLM_DATA_POLICY=external`, `LLM_ALLOW_EXTERNAL_ANSWER=1`은 로컬에서만. 사용자 조건 원값은 보내지 않는다. 배포는 `self_hosted` | `deploy/docker-compose.yml`, `deploy/llm_gateway/app.py`, `agent/llm/router.py`, `api/README.md` | `LLM_ALLOW_EXTERNAL_ANSWER`를 비운다(설명은 규칙 판정·템플릿으로) | |

### 2-3. 설계서 대조 (X-1~X-6)

| ID | 결정 | 반영 위치 | 되돌리는 법 | 팀 결정 |
|---|---|---|---|---|
| X-1 | 판정 표기는 코드 문구 유지: "조건 충족(참고) / 조건 미충족 / 확인 필요". "신청 가능"은 단정 금지 원칙과 충돌 | `web/lib/labels.ts`. 기획보고서 NFR-N02·FR-N04 등, 기초 설계 §1·§8 문구 반영(2026-11-29) | `labels.ts` 문구를 바꾼다 | |
| X-2 | soft 조건 불충족은 확인 필요(NEEDS_CHECK), hard 불충족만 조건 미충족 | `tools/graphrag/evaluator.py`(D-2). 기초 설계 §7.1 요건 합성에 hard/soft 구분 반영(2026-11-29) | 평가기 결합 규칙을 바꾸고 판정 영향을 다시 잰다 | |
| X-3 | 수집 지연 경고는 API·챗봇 모두 48시간 | `api/core/config.py`(`APP_STALE_HOURS` 기본 48), `agent/graph.py`(`STALE_HOURS=48`) | 두 값을 함께 바꾼다. 지금 데이터가 2026-11-24 수집이라 경고가 뜬다 | |
| X-4 | 챗봇 이벤트(`route/verdict/token/citation/banner/done`)·요청(`question·notice_id`) 이름은 코드 유지, API 명세 H-01을 코드에 맞춤. `done.timing` 추가 | `docs/design/API_명세서_v0.1.md` H-01, `agent/orchestrator.py` | 명세 이름으로 코드와 화면을 함께 바꾼다 | |
| X-5 | `evaluation_id` = `ev_` + sha256(프로필 + 데이터 버전)[:24]. DB에 저장하지 않고 메모리 캐시 30분, 지나면 410 `EVALUATION_EXPIRED`. E-02 GET·E-03·E-04·N-03 구현 | `api/services/evaluations.py`, `api/routers/eligibility.py`, `api/routers/notices.py` | Supabase 표에 판정을 저장하는 방식으로 바꾼다(`TTL_SECONDS`만 바꿀 수도 있음) | |
| X-6 | 시스템 표 정의 SQL을 저장소에 둠. **2026-11-30 적용함**(사용자 요청): `.env`의 `SUPA_URI`(Session pooler, 서울)가 가리키는 빈 프로젝트에 한 트랜잭션으로 두 번 실행해 둘 다 성공. 확인: 표 11개 모두 RLS 켜짐, 가입 트리거 `on_auth_user_created`, 확장 `vector` 0.8.2·`pgcrypto`. `anon`은 `profiles` 외 모두 읽기 거부(`profiles`는 정책상 0행), 로그인 사용자는 운영 표(`audit_logs`·`eval_runs`·`ingest_runs`·`review_queue`) 거부, `anon` 쓰기 거부(모두 되돌린 트랜잭션에서 시험). `supabase/tests/10_rls_checks.sql`은 `auth.users`에 시험 사용자를 넣으므로 실제 DB에서는 돌리지 않았다(로컬 29개 통과는 2026-11-29) | `supabase/migrations/20261129000000_system_tables.sql` | 표를 지우는 SQL은 따로 없다. 바꿀 때는 새 마이그레이션 파일을 더한다 | |

X-6에서 설계 초안과 다르게 잡은 곳(팀 확인 필요):
- `user_conditions`: 사용자당 여러 조건(API P-01을 따름, 설계 §8은 1행)
- `review_queue`: 공고 단위·대문자 상태(지금 코드를 따름, 설계 §8은 요건 단위)
- `ingest_runs`: 출처·상태 대문자, G2B 추가
- 운영 표는 서비스 키 전용. 관리자 화면은 API를 거친다
- `consents`·`applications`·`application_forms`는 API 명세에서 왔다(표 이름은 제안)
- `notice_chunks`(pgvector)는 임베딩 차원(ADR-1)이 정해진 뒤

### 2-4. 배포·평가 자동화·다시 수집 (DEP-1, DATA-1)

| ID | 결정 | 반영 위치 | 팀 결정 |
|---|---|---|---|
| DEP-1 | 배포는 2026-11-30 AWS(CPU 서버, Docker)(처음엔 11-29, 사용자가 하루 미룸). 이미지 빌드·자동 배포(CD)는 그때 만든다. vLLM은 RunPod. 평가 자동화는 로컬 MLflow 서버로 시작하고 DagsHub(원격 MLflow) 연결은 나중에 검토. tracking URI는 환경변수로 받아 바꿀 수 있게 한다 | REVIEW 문서 2-8, `docs/design/API_명세서_v0.1.md` §1 | |
| DATA-3 | 일일 데이터 파이프라인. 서버 크론(UTC 20:30 = KST 05:30)이 `deploy/aws/pipeline.sh`로 `tools/pipeline/daily.py`를 돌린다: 수집(기업마당·K-Startup, K-Startup 범위는 실행일 기준 1년으로 굴림) → 파싱 → 첨부(새 공고 파일만, DATA-4부터 kordoc·OCR) → 정리층 → 검증(중복·고아 청크·모집 중 절반 넘게 감소면 멈춤) → **마감 공고는 스냅숏에서 빼 `data/archive/closed/`로 옮김**(지우지 않음, ID로는 계속 찾음, 검색 청크는 90일 안 마감분만) → LATEST 교체 → 그래프 내보내기·Aura 적재(`--prune` 없음) → 검수 큐·Supabase → (DATA-4) 벡터 색인 → 수집 기록 → 오래된 원본 정리. 끝나면 API를 다시 띄우고 데이터 버전이 안 맞으면 앞 스냅숏으로 되돌린다. 사용자 결정(2026-11-30, 팀 검토 전). 설계 문서의 F-4(주 1회 수동, 적재 전 승인)를 바꾼다 | `tools/pipeline/daily.py`·`archive.py`, `deploy/aws/pipeline.sh`, `GUIDE_배포점검` §9 | 크론 줄을 지우면 멈춘다(`crontab -e`). 마감 분리를 되돌리려면 보관소 공고를 스냅숏에 다시 합친다 | |
| DATA-1 | 기업마당 API는 마감 안 된 공고만 준다. 다시 수집(2026-11-29)할 때 이전 정리층에 있었는데 없어진 기업마당 공고 85건을 지우지 않고 `CLOSED`로 이어 둔다. 개발용 정답 30건 중 2건이 여기에 들어 서비스·그래프가 30건을 유지한다. 사용자 결정(2026-11-29, 팀 검토 전) | `tools/preprocess_notices.py`(`carry_closed`, `--carry-closed-from`), `data/cleaned/20261129/cleaning_report.json`의 `carried_closed`, `docs/data/PREPROCESS_정리층_설계와_결과_v0.1.md` §7 | `--carry-closed-from none`으로 다시 만든다(정답 2건이 빠짐) | |

### 2-5. 오류 제보 (R-1) — 팀 결정 뒤 수정 필요

사용자 결정(2026-11-29, 팀 검토 전): 화면설계서 EX-03의 "오류 제보" 버튼을 **우선 만들어 켠다**. 받을 곳은 팀이 정하지 않았으므로 임시로 서버 로컬 파일에 남기고, **팀이 정하면 저장소를 바꾼다**.

| 항목 | 지금(임시) | 팀이 정할 것 |
|---|---|---|
| 받을 곳 | `data/reviews/error_reports.jsonl`(서버 디스크, git 제외). 서버를 새로 만들면 사라진다 | Supabase 표(`error_reports` 등, X-6에 추가) / 이슈 트래커 / 다른 곳 |
| 받는 내용 | 공고 ID, 로그인 ID, 종류 4개(조건 해석·원문 누락·판정 결과·기타), 내용 500자, `evaluation_id`, 사유 코드. 이메일은 남기지 않음 | 종류 목록, 첨부(캡처) 허용 여부 |
| 입력 보호 | 판정·목록과 같은 입력 가드(식별 정보·지시 주입 422), 같은 사용자 10분에 5건(메모리) | 한도 |
| 읽는 곳 | 관리자 화면 `/admin/reports`(최근 순, 종류별 건수·필터, 공고 ID 검색, 공고 원문·검수 큐 링크). API `GET /api/admin/reports`. 처리 상태는 줄마다 버튼으로 바꾼다(임시 4단계 `NEW` 새 제보·`IN_REVIEW` 확인 중·`RESOLVED` 반영함·`DISMISSED` 해당 없음, 되돌리기 가능, 메모 300자, 처리자·시각·이력 남김, `PATCH /api/admin/reports/{report_id}`) | 처리 담당, 검수 큐(Q-1)와 잇는 법, 상태 단계와 옮겨도 되는 순서 |
| 보관 | 정하지 않음(지우지 않음) | 보관 기간·삭제 방법(개인정보 처리 방침과 함께) |

- 반영 위치: `web/app/admin/reports/page.tsx`(관리자 목록), `api/routers/reports.py`, `api/repositories/error_reports.py`, `api/dependencies/__init__.py`(`get_report_store`), `web/components/ErrorReport.tsx`, `web/app/api/notices/[id]/reports/route.ts`, 시험 `tests/test_report_api.py`
- 팀 결정 뒤 고칠 곳: 저장소는 `ErrorReportStore`만 바꾼다(라우터·화면은 그대로). Supabase로 가면 X-6 SQL에 표와 RLS를 더한다
- 되돌리는 법: `NoticeDetail.tsx`의 오류 제보 버튼을 다시 `disabled`로 두고 `reports` 라우터를 뺀다

## 3. 임시 기본값 (사용자가 고르지 않음, 팀 검토 전)

| ID | 질문 | 지금 값 | 고칠 곳 | 팀 결정 |
|---|---|---|---|---|
| T-1 | 입력 가드 반복 차단(임시 기본값 2026-11-29) | 같은 사용자의 주입 시도 10분에 3번이면 429 `RATE_LIMITED`. 메모리 보관이라 서버를 다시 켜면 풀린다 | `APP_INJECTION_LIMIT`, `APP_INJECTION_WINDOW_MIN`(`api/core/ratelimit.py`) | |
| M-1 | 입력 구간 경계(API-9) | 명세 §3.1 제안 그대로 `GET /api/meta`의 `bands` | `api/services/meta.py` | |
| M-3 | 출처 이용 조건 주소 | 기업마당은 API 안내 페이지, K-Startup·나라장터는 공공데이터포털 첫 화면 | `api/services/meta.py` | |
| M-9 | 검수 큐 후보 모양 | 규칙 후보 조건 문구 위치, 법령 이름 속 규모 낱말 빼기, 모델 후보 단위 코드 변환, 파일럿 공고 우선 검수 | `tools/requirement_review_queue.py` | |
| Q-1 | 큐 저장소 | **사용자 결정(2026-11-30, 팀 검토 전): 서버는 Supabase `review_queue`**(`REVIEW_STORE=supabase`), 로컬 기본은 jsonl. 큐를 다시 만들면 `tools/sync_review_queue_supabase.py --push`로 맞춘다(검수한 행은 화면 정보·우선순위만 바꾸고, 원문이 바뀌면 `stale_source`). 4,752행 옮김 | `api/repositories/review_queue_supabase.py`, `tools/sync_review_queue_supabase.py` | |
| Q-2 | 검수 순서 | 모집 중 → 마감 14일 이내 → 마감일 | 같은 파일 | |
| Q-3 | 공고 전체 확인 기준 | 미정(체크 여부만 봄) | `docs/DESIGN_요건검수큐_v0.1.md` §6 | |
| Q-4 | 개발 정답과 서비스 검수가 겹칠 때 | 개발 정답 우선 | `tools/graphrag/gold_bridge.py` | |
| Q-5 | 사전 채움 | 규칙만(모델은 선택) | `tools/requirement_review_queue.py` | |
| Q-6 | 검수 요건 Aura 적재 | 안 함(서비스는 파일) | 같은 파일 | |
| Q-7 | "원문에 조건 없음" + 전체 확인 공고의 ELIGIBLE | 허용(Q-3과 함께) | 평가기 | |
| L-1 | 관리자 지정 | 환경변수 허용 목록(`ADMIN_EMAILS`, `ADMIN_USER_IDS`). X-6 SQL에 `profiles.role`도 있음 | `api/dependencies/auth.py` | |
| L-2 | 로그인 방법 | Google + 이메일 링크. **Google 켬(2026-11-30)**: Supabase Google 제공자 + Google Cloud OAuth 클라이언트(웹). 로컬 `/login` → Google → Supabase 콜백 → `/login`으로 로그인 확인, 가입 트리거가 `profiles`(role=user)를 만듦. 동의 화면이 테스트 상태면 테스트 사용자만 로그인된다. 배포 웹 주소가 정해지면 Google 승인 원본·Supabase Site URL·Redirect URLs에 더한다 | Supabase 설정, Google Cloud 콘솔 | |
| L-3 | 거절한 관리자 접근 기록 | 앱 로그(`jiwongak.audit`), `audit_logs` 표가 생기면 거기로 | `api/dependencies/auth.py` | |

## 4. 아직 남은 사람 작업

- 2026-11-30: ~~X-6 SQL 적용~~(적용함). ~~`.env`에 `SUPABASE_URL`·`SUPABASE_KEY`·`SUPABASE_SECRET_KEY` 넣기~~(넣음, Auth·JWKS·서비스 키 확인, 배포 점검 Supabase 오류 0). 남은 것: Aura 이전, ~~Google 로그인 켜기~~(켬, 로컬 로그인 확인), AWS 배포
- ~~Drive 기획보고서 NFR-N02, 기초 설계 §7.1·§8 문구 수정(X-1·X-2)~~ 2026-11-29 반영(기획보고서 v3.10, 기초 설계 v3.9)
- R-1: 오류 제보를 받을 곳·처리 담당·보관 기간을 정하고 저장소를 바꾼다(지금은 서버 로컬 파일)
- 팀 회의에서 이 문서의 "팀 결정" 칸 채우기. 바꾸는 항목은 해당 PR을 따로 연다

## 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-12-01 | EVAL-13 사회적경제 기업은 인증(결정 시트 1-2 ①, EVAL-12를 바꿈) |
| 2026-12-01 | EVAL-12 사회적경제 기업은 기업 형태(결정 시트 1-2 ②) |
| 2026-12-01 | EVAL-11 G-1 조건부 soft |
| 2026-12-01 | EVAL-10 조건 추출 채점 규칙 결정 시트 반영(1-2 보류) |
| 2026-12-01 | EVAL-9 근거 표시 개선(설명 지시문 v0.3, 공고명 대괄호 문장 끊기 고침) |
| 2026-12-01 | EVAL-6 사업 형태·업종·지역 규칙 후보, EVAL-7 DagsHub 이전, EVAL-8 답변 포함 CRAG 평가. 결정 시트 `docs/MEETING_조건추출_채점규칙_결정시트_2026-12-01.md`, 검수 안내 `docs/REVIEW_검색판정_엇갈린28쌍_검수안내_v0.1.md` |
| 2026-12-01 | EVAL-3 검수 큐 규칙 후보 고침, EVAL-4 검색 섞기 유지, EVAL-5 CRAG 판정 한 번 유지·반복 평가 추가. 검색 판정 엇갈린 28쌍 사람 검수 시트(`data/eval/retrieval/v1_1/human_labels.csv`) |
| 2026-11-30 | DATA-3 일일 데이터 파이프라인·마감 공고 보관소 추가 |
| 2026-11-30 | DATA-4 첨부 kordoc 추출·OCR, 일일 벡터 색인 갱신 추가 |
| 2026-11-30 | OBS-1 Langfuse 관측(무료 한도 상한) 추가 |
| 2026-11-30 | DATA-4에 builtin 대 kordoc 검색 평가 결과 추가(MLflow `retrieval` suite) |
| 2026-11-30 | 검색 qrels v1.1 보강(새 쌍 468, v1 유지)·MLflow `crag` suite 추가, DATA-4 결과를 보강 판정 기준으로 고침 |
| 2026-11-30 | EVAL-2 SQL 대 온톨로지 비교에 독립 정답 대비 정확도 추가 |
| 2026-11-30 | DEP-2 자동 배포(OIDC + SSM) 워크플로·IAM 정책 틀 추가 |
| 2026-11-30 | DATA-2 은 라벨 2차 100건·합성 변형 11건 추가 |
| 2026-11-30 | EVAL-1 평가 방식 두 가지(엄격·쉬운) 추가 |
| 2026-11-30 | L-2 Google 로그인 켬, 로컬에서 로그인·profiles 생성 확인 |
| 2026-11-30 | Supabase 키 3개 확인. `SUPABASE_URL`에 `/rest/v1`이 붙어도 기본 주소만 쓰게 고침 |
| 2026-11-30 | X-6 SQL을 Supabase에 적용, 확인 결과 기록 |
| 2026-11-29 | R-1 처리 상태 버튼(임시 4단계) 추가 |
| 2026-11-29 | R-1 관리자 화면 `/admin/reports` 추가(처리 상태 바꾸기는 팀 결정 뒤) |
| 2026-11-29 | R-1(오류 제보 우선 만들기, 받을 곳은 팀 결정 뒤 수정) 추가 |
| 2026-11-29 | X-1·X-2 문구를 기획보고서(md·docx v3.10)·기초 설계(v3.9)·KPI 초안에 반영 |
| 2026-11-29 | DATA-1(마감 공고 이어 두기) 추가, D-1을 DEP-1로(판정 규칙 D-1과 겹쳐서), 배포일 11-30으로 |
| 2026-11-29 | X-6 SQL 로컬 시험 통과, 11-30 계정 이전 일정 반영 |
| 2026-11-29 | 처음 작성: U-1~U-10, X-1~X-6, 배포·평가(DEP-1), 임시 기본값 모음 |
