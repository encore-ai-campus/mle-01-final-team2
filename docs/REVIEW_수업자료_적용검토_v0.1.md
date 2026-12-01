# 수업 자료 적용 검토 (day02~79) v0.1

- 작성: 2026-12-01
- 대상: `C:\Users\Playdata\Desktop\class`의 6개 과정(파이썬, 데이터 분석, LLM 에이전트, 지식그래프, 고급 에이전트, 딥러닝)과 OpenAI Decisions 예제
- 방법: day마다 교안 노트북과 README를 읽었다(과제는 제목만 봤다). 이미 하는 일인지는 저장소를 grep해 확인했다. 핵심 빈칸 몇 가지는 직접 다시 확인했다. 채팅 이력 없음, 그래프 적재 이력 없음, 리랭커 없음, 신뢰구간 없음, RRF 1:1, SFT 체크포인트 저장 안 함이 그것이다. 나머지 "이미 하고 있음/없음" 판단은 grep 기준이라 틀린 것이 섞여 있을 수 있다
- 상태: 제안 목록이다. 아무것도 적용하지 않았다. 팀 검토 전이다

## 0. 먼저 할 만한 것 (전체 상위 10)

| 순위 | 할 일 | 출처 day | 손댈 곳 | 왜 |
|---:|---|---|---|---|
| 1 | 대화 이력(최근 2~3턴)과 지시어 해소("그 공고 마감은?") | 18, 52 | `api/schemas/chat.py` `ChatRequest`, `agent/orchestrator.py` | 지금은 단일 턴이라 후속 질문을 못 푼다. 여러 강의 검토에서 공통으로 빈칸으로 꼽혔다 |
| 2 | 검색 청크 앞뒤 확장(i±1, 같은 섹션이 여럿이면 섹션 전체) | 19, 46 | `agent/agents/notice_qa.py` `n_refine` 앞 | `chunk_id`가 이미 `공고#섹션:i`라 구현이 작다. 목록형 답이 잘리는 부분 정답 문제를 직접 겨냥한다 |
| 3 | 리랭커 추가와 RRF 가중치 조정 | 47, 48 | `agent/rag/hybrid.py`, `tools/retrieval_eval.py` | 가중치는 1:1, k=60 기본값 그대로이고 리랭킹 단계가 없다 |
| 4 | 평가 점수에 부트스트랩 95% 신뢰구간과 짝 비교 검정(McNemar·Wilcoxon) | 08, 09 | `tools/evaluate_conditions_v12.py`, `tools/verdict_accuracy.py`, `tools/eval_gate.py` | 정답이 30건이라 F1 차이가 노이즈일 수 있다. 게이트 허용 하락폭의 근거도 된다 |
| 5 | 검색 레일: 공고·첨부 청크 속 숨은 지시 거르기 | 62, 63 | `agent/graph.py` `n_search` 뒤, `agent/guards.py` `INJECTION` 재사용 | 입력·출력 가드는 있지만 검색 결과 쪽 방어층은 비어 있다 |
| 6 | 레드팀 셋 + 정상 대조군으로 차단율·오차단율 측정, 게이트 연결 | 62, 64 | `data/eval/guard/`(새로), `tools/eval_gate.py` | 입력 가드 시험이 3개뿐이다 |
| 7 | 그래프 적재 이력(`first_run`/`last_run`)과 실행분 되돌리기 | 41 | `tools/sync_graph_neo4j.py` | "오늘 새로 생긴 요건" 조회, 특정 실행만 롤백, `ingest_runs`와 연결이 가능해진다 |
| 8 | vLLM 구조화 출력(json_schema)으로 조건 JSON 강제 | 14, 75 | `tools/sft_eval_model.py` `complete()`, 서빙 설정 | 파싱 실패를 없앤다. 설계서에 공백으로 남아 있다 |
| 9 | vLLM 서빙 벤치마크(TTFT·TPOT·goodput·비용)와 prefix caching 비교 | 76 | `tools/measure_llm_serving.py`(새로) | KPI P-01·P-06이 비어 있다. 조건 추출 프롬프트는 앞부분이 길고 같아 캐시 효과가 클 수 있다 |
| 10 | 임베딩 모델 비교로 ADR-1 닫기(KURE-v1·bge-m3·e5·text-embedding-3-small) | 12, 74 | `tools/retrieval_eval.py` | `agent/rag/embedder.py`·`config/models.yaml`에 미결로 남아 있다 |

그 다음 후보:
- CRAG 답변 지표를 회귀 게이트에 넣기(day61)
- text2cypher 서비스 연결(day49)과 실행 전 EXPLAIN 검사(day42)
- 유사 공고 추천(day31)
- 미해석 요건 군집(day13)
- SFT 에폭별 저장과 F1로 에폭 고르기(day66·72)
- 은 라벨 숫자 대조와 학습·시험 유사 중복 검사(day69)

---

## 1. 파이썬 (day02~05)

### day02 변수·제어문 / day03 함수·자료구조 / day04 파일·예외·모듈
- 핵심: 파이썬 기초
- 적용: 해당 없음. 이미 jsonl, 단계별 예외 격리(`tools/pipeline/daily.py`), dataclass 설정(`tools/graphrag/evaluator.py`)을 쓴다
- 우선순위: 하

### day05 데이터 수집
- 핵심: 공공 API 페이지 처리, 키 관리, 정적·동적 크롤링
- 적용: 수집이 끝날 때 API가 알린 총건수(`totalCount`)와 실제로 받은 건수를 비교해, 다르면 실행 요약에 경고를 남긴다(`tools/collect_bizinfo.py`, `tools/collect_kstartup_full.py`). 동적 크롤링은 필요 없다(두 출처 모두 공식 API)
- 이미 하고 있음: 재시도·백오프, totalCount 기록
- 우선순위: 하

## 2. 데이터 분석 (day06~13)

### day06 판다스 기초
- 핵심: 결측·이상치 진단, 정제
- 적용: 숫자 조건값(지원금액·업력·나이)에 IQR·Z-score 이상치 표시 리포트를 만든다. 단위 오인식(만원/원, 나이 300세)을 잡는 데 쓴다(`tools/normalize_values.py` 결과 대상)
- 이미 하고 있음: 결측·중복·분포 집계(`tools/eda_domain.py`)
- 우선순위: 중

### day07 EDA·시각화
- 핵심: groupby·pivot·crosstab, 차트 고르기
- 적용: 판정 결과를 출처 × 판정 교차표로, 조건 유형별 F1을 표로 만들어 MLflow artifact로 올린다(`tools/eval_mlflow.py`)
- 이미 하고 있음: EDA 그림(`docs/figures/eda_*.png`)
- 우선순위: 하

### day08 기술통계·추론통계
- 핵심: 점추정보다 구간추정. 표본이 작으면 표준오차가 크다
- 적용: 조건 F1과 판정 정확도에 공고 단위 부트스트랩 95% 신뢰구간을 붙이고 MLflow에 `f1_ci_low`/`f1_ci_high`를 기록한다. 게이트의 고정 허용 하락폭을 신뢰구간과 견준다
- 이미 하고 있음: 없음
- 우선순위: **상**

### day09 가설검정·회귀
- 핵심: 짝 비교(paired t·Wilcoxon), 카이제곱, 효과크기, A/B 표본크기
- 적용:
  1. 추출기 비교(규칙 v4 대 QLoRA, `tools/llm_extraction_ab.py`)에서 조건별 맞음·틀림에는 McNemar, 공고별 F1에는 Wilcoxon을 쓴다
  2. 검출하려는 차이로부터 필요한 정답 공고 수를 거꾸로 계산해 정답셋 확장 목표의 근거로 쓴다
- 이미 하고 있음: `tools/eda_domain.py`의 2×2 카이제곱뿐(평가 쪽은 없음)
- 우선순위: **상**

### day10 데이터 분석 종합
- 핵심: 문제 정의 → 품질 → 전처리 규칙 → EDA → 검정 → 인사이트
- 적용: 최종 보고서를 이 순서로 구성한다. 전처리 규칙을 "항목·문제·처리·근거" 표 하나로 정리한다
- 이미 하고 있음: `cleaning_report.json`, `normalization_report.json`
- 우선순위: 중

### day11 텍스트 전처리·분석
- 핵심: 형태소 분석(kiwipiepy), 도메인 불용어, TF-IDF 차이 특징어, n-gram
- 적용:
  1. BM25 토크나이저(지금은 글자 2-gram, `tools/graphrag/search.py`)에 형태소 토큰을 더한 변형을 `tools/retrieval_eval.py`로 비교한다
  2. 규칙 v4가 놓친 조건 문장과 조건 없는 문장을 TF-IDF로 견줘 특징어를 뽑고, 새 규칙 후보로 쓴다
- 이미 하고 있음: 정규식 정제(`tools/preprocess_notices.py`)
- 우선순위: 중(2번은 상에 가까움)

### day12 텍스트 임베딩
- 핵심: 의미 검색, 모델 카드 확인 목록(최대 입력 길이), KMeans·실루엣
- 적용:
  1. 관련 공고 묶기(지금은 제목 키만 봄)에 임베딩 유사도를 더해 기업마당·K-Startup 사이의 중복·재공고를 찾는다
  2. ADR-1 임베딩 선정에 확인 목록(최대 토큰, 한국어 성능, 차원, 라이선스)을 쓴다
- 이미 하고 있음: BM25+dense RRF(`agent/rag/hybrid.py`), 잘린 청크 수 기록(`agent/rag/embedder.py`)
- 우선순위: 중

### day13 토픽 모델링 심화
- 핵심: UMAP·HDBSCAN·BERTopic, c-TF-IDF 키워드
- 적용:
  1. 해석하지 못한 요건(REQ_UNPARSED) 문장을 군집해 규칙에 없는 요건 유형과 그 건수를 본다. 다음 규칙과 SFT 라벨링의 순서를 정하고, "확인 필요"가 많은 이유를 데이터로 설명한다
  2. 개념에 연결되지 않은 표기를 군집해 별칭 후보(`data/ref/concept_aliases_v0.1.json`)를 만든다. 넣기 전에 사람이 검수한다
- 이미 하고 있음: 없음
- 우선순위: **상**

## 3. LLM 에이전트 (day14~23)

### day14 OpenAI API 활용
- 핵심: 구조화 출력, `Literal` 스키마, 형식은 맞지만 값이 틀린 경우의 검산
- 적용:
  1. 일일 추출 경로의 vLLM 호출에 구조화 출력(json_schema)을 붙인다(→ day75)
  2. 추출값 검산: 최소 ≤ 최대, 단위, 숫자가 원문에 실제로 있는지. 실패하면 검수 큐로 보낸다(`tools/requirement_review_queue.py`)
- 이미 하고 있음: LLM 도구의 `response_format`(`tools/extract_condition_candidates_llm.py`), OCR 낮은 신뢰 표시
- 우선순위: 중

### day15 RAG 벡터검색
- 핵심: Top-K, 메타 필터, 근거 없으면 "모른다", 출처 표시
- 적용: 해당 없음(모두 하고 있음: `agent/rag/hybrid.py`, `tools/graphrag/search.py`, `agent/agents/notice_qa.py`)
- 우선순위: 하

### day16 RAG 파이프라인
- 핵심: 파서 고르기, 청크 순위 → 문서 순위로 접어 평가, 한 번에 변수 하나만 바꾸기
- 적용: 청크 크기·분할 기준을 바꾼 A/B를 `tools/retrieval_eval.py`로 비교한 표를 만든다
- 이미 하고 있음: 공고 순위 지표(`tools/retrieval_eval.py`), 질문에서 조건 뽑기(`agent/graph.py` `profile_from_text`)
- 우선순위: 하

### day17 데이터베이스·Supabase pgvector
- 핵심: 제약·트랜잭션, pgvector는 rpc 함수로, "필터로 좁히고 의미로 정렬"
- 적용: 지금 dense 색인은 로컬 파일이다. API 서버를 늘리거나 매일 갱신하는 데 부담이 생기면, 공고 필터와 의미 정렬을 한 번에 하는 `match_chunks` rpc를 Supabase에 둔다(표 생성은 팀 결정 뒤)
- 이미 하고 있음: pgvector PoC(`tools/pgvector_poc.py`), RLS 시험
- 우선순위: 하

### day18 LangChain 기본 (대화 기억)
- 핵심: 최근 N턴 history와 다듬기, 장기 기억
- 적용: `ChatRequest`에 `history`(최근 2~3턴, 글자 수 상한)를 더해 오케스트레이터의 계획·경로 결정과 notice_qa의 질의 재작성에만 쓴다. history에도 입력 가드를 똑같이 건다
- 이미 하고 있음: 되묻기 횟수(`ask_count`), 폼 값 병합
- 우선순위: **상**

### day19 LangChain 에이전트·도구
- 핵심: 도구는 좁게, 실패는 문자열로. 청크 순번으로 앞뒤 문맥 살리기. Text-to-SQL 두 겹 가드
- 적용: 검색된 청크의 같은 섹션 i±1을 붙여 답변 문맥으로 넘긴다(→ day46과 같은 일)
- 이미 하고 있음: text2cypher 검증(`agent/rag/text2cypher.py`), 평가(`tools/eval_text2cypher.py`)
- 우선순위: **상**

### day20 ReAct 멀티툴·평가셋
- 핵심: 도구 이름·설명이 선택을 좌우, 인용 실재 검증, 평가셋 점검
- 적용: CRAG·notice_qa 지표를 질문 유형 × 출처별로 쪼개 보고한다(`tools/eval_crag.py` aggregate)
- 이미 하고 있음: 인용 실재 검증, 사람 라벨과 kappa, 라우팅 평가, 정답셋 점검
- 우선순위: 하

### day21 데이터분석 자동화 (MCP, 미들웨어)
- 핵심: MCP 구조, 호출 상한·재시도·모델 대체·PII·사람 승인 미들웨어
- 적용(선택, 시연용): 공고 검색과 자격 판정을 MCP 서버로 노출해 MCP 호스트에서 쓰게 한다
- 이미 하고 있음: 계획·성찰·재계획, 호출 상한, 모델 대체, 가드
- 우선순위: 하

### day22 에이전트 품질·관측성
- 핵심: 점수 기반 자기 비평 루프, Langfuse 트레이스·프롬프트 버전·세션
- 적용:
  1. Langfuse 트레이스에 `session_id`와 `prompt_version`을 붙인다(각 에이전트의 `PROMPT_VERSION`은 이미 있음)
  2. 사용자 오류 제보(`api/routers/reports.py`)와 오프라인 평가 점수를 트레이스 점수로 붙여 "점수 낮은 트레이스부터 디버깅"하게 한다
  3. (선택) 확신이 낮은 추출만 비평 LLM으로 누락·과추출을 점검한다
- 이미 하고 있음: Langfuse 트레이스와 무료 한도(`agent/observability.py`), 인용 검증 reflect
- 우선순위: 중

### day23 Streamlit 대시보드
- 핵심: 이미 있는 코어를 UI에 붙이기, 캐싱, 스트리밍
- 적용(팀 내부용): 일일 파이프라인 실행 기록과 MLflow 지표를 한 화면에서 보는 운영 대시보드. 관리자 화면(`api/routers/admin.py`)과 겹치면 하지 않는다
- 우선순위: 하

## 4. 지식그래프 (day27~42)

### day27 그래프DB 개념 / day28 Neo4j 설치 / day29 Cypher 기초
- 핵심: LPG·RDF, 노드·관계·속성 고르기, MERGE 멱등 적재
- 적용: 해당 없음(`docs/submission/ontology/schema.cypher`, `tools/sync_graph_neo4j.py`). `ON CREATE SET`은 day41로 합친다
- 우선순위: 하

### day30 Cypher 심화
- 핵심: 가변 길이 경로, `EXISTS{}`, `OPTIONAL MATCH` 뒤 WHERE 위치 함정
- 적용: text2cypher 프롬프트 예시에 `OPTIONAL MATCH … WHERE x IS NULL` 패턴과 틀린 WHERE 위치 예를 넣고, 같은 유형 질문을 평가셋(`tools/build_text2cypher_set.py`)에 더한다
- 이미 하고 있음: 홉 상한 검사
- 우선순위: 하

### day31 집계·인덱스·추천 랭킹
- 핵심: 공유 이웃 수로 랭킹, 최소 지지도, `count{}`, 인덱스와 EXPLAIN
- 적용:
  1. **비슷한 공고 추천**: 두 공고가 공유하는 개념(지역·업종·대상) 수와 Jaccard 비율로 줄 세우고, 공유 2개 이상·마감 전만 남긴다. `api/repositories/graph.py`에 더하고 공고 상세 화면에 붙인다
  2. 제목 부분 일치 검색에 TEXT 인덱스를 검토한다
- 이미 하고 있음: UNIQUE 제약, 색인 15개
- 우선순위: 중(추천은 상에 가까움)

### day32 지식그래프 구축·적재
- 핵심: 키는 현실 ID, MERGE에는 키만, 날짜는 값과 정밀도를 함께
- 적용: 마감일에 정밀도 속성(일·월·상시·예산 소진 시)을 두는 것을 검토한다(`tools/graphrag/build.py`)
- 이미 하고 있음: 제약 → 노드 → 관계 → prune 순서, 1000행 묶음
- 우선순위: 하

### day33 GDS 중심성 / day34 GDS 커뮤니티·유사도
- 핵심: PageRank, Leiden, nodeSimilarity
- 적용: 운영에는 쓰지 않는다(Aura 등급에 GDS가 있는지 확인 필요). 유사 공고는 day31의 Cypher로 충분하다. 공고-개념 군집과 지원 분야 분류를 비교하는 NMI 분석은 발표용으로만 선택적으로 한다
- 우선순위: 하

### day35 벡터 검색·GraphRAG
- 핵심: 청크를 개체에 연결, 점수를 섞기 전에 눈금 맞추기
- 적용: 해당 없음(우리 하이브리드는 RRF라 순위로 합친다)
- 우선순위: 하

### day36 정보추출·NER / day37 트리플·온톨로지
- 핵심: 유형 검증 → 원문 등장 확인 → 중복 제거, 관계 시그니처, 근거 등급
- 적용: 해당 없음(원문 일치 검사 `tools/graphrag/extract_req.py`, `evidence_source`·`reviewed` 속성, 점검 V20~V22)
- 우선순위: 하

### day38 추출 품질 검증
- 핵심: 형식·인용·의미·정답 목록 네 가지 질문, 고친 뒤 "새 오류와 잃은 정답"을 함께 봄
- 적용:
  1. 정답 없는 새 공고에서 하루 N개 조건을 무작위로 뽑아 검수 큐에 "표본"으로 넣고 통과율을 남긴다. 지금 F1은 정답 30건에만 해당하고, 실제 운영 공고에서의 정밀도는 보이지 않는다
  2. 규칙 판을 바꿀 때 새 오류와 잃은 정답을 따로 표로 낸다(`tools/condition_error_analysis.py`)
- 우선순위: 중

### day39 엔티티 정규화
- 핵심: 표준 ID, 중복 통합, 쌍 단위 정밀도·재현율
- 적용: 별칭 → 개념 연결이 맞는지 표본을 사람이 판정해 쌍 단위 정밀도를 잰다(`tools/graphrag/concept_aliases.py`에는 coverage만 있음)
- 우선순위: 중

### day40 KG 자동화 파이프라인
- 핵심: 자동 그래프를 정답과 비교, 청크 크기·겹침 재측정
- 적용: 색인 청크 크기·겹침 2~3가지를 `tools/retrieval_eval.py`로 비교한다(day16과 같은 일)
- 우선순위: 하

### day41 KG 증분 적재
- 핵심: 관계마다 `batch_id`를 `ON CREATE SET`으로 남겨 재실행에 안전하고, 특정 적재분만 되돌림
- 적용: `tools/sync_graph_neo4j.py`가 쓸 때 `first_run`(처음 만든 실행)과 `last_run`(마지막으로 확인한 실행)을 남긴다. 비교(diff)에서는 이 두 속성을 뺀다. 오늘 새로 생긴 요건 조회, 실행분 롤백, `ingest_runs` 연결이 가능해진다. 오늘 겪은 로컬 덮어쓰기 사고(적재 기록 §14) 같은 일을 되돌리기도 쉬워진다
- 이미 하고 있음: prune·`--max-delete`, 오래된 파일 멈춤 장치, 되돌림 검증(S4)
- 우선순위: **상**

### day42 도메인 GraphRAG
- 핵심: 실행 전 EXPLAIN 검사, `answer`+`evidence_ids` 구조, 근거 없으면 보류, 전역(Global) 질문
- 적용:
  1. text2cypher 운영 경로(`api/repositories/graph.py` `read_cypher`)에서 실행 전에 EXPLAIN으로 오류와 예상 행 수를 본다(지금은 평가 스크립트에만 있음)
  2. "전체 공고에서 많이 나오는 요건은?" 같은 전역 질문은 미리 만든 집계 Cypher로 보낸다(오케스트레이터 경로 + `tools/eval_routing.py`)
- 우선순위: 중

## 5. 고급 에이전트 (day46~64)

### day46 청킹 전략·RAPTOR
- 핵심: 고정 길이·의미 경계·부모-자식·문장 창·자동 병합 청킹 비교
- 적용: 같은 섹션 청크가 2개 이상 잡히면 섹션 전체로 합치고, 1개면 i±1을 붙인다(`notice_qa.py` `n_refine` 앞). 지금 청크는 겹침 없이 최대 900자다. RAPTOR는 하지 않는다(제목 요약 섹션이 이미 공고 단위 요약 역할)
- 우선순위: **상**

### day47 하이브리드 검색·질의 변환
- 핵심: BM25+Dense RRF 가중치를 Recall로 고르기, Self-Query·HyDE·Multi-Query·질문 분해
- 적용:
  1. RRF 가중치(0.5/1/2)와 k(10/60) 조합을 `tools/retrieval_eval.py`에 넣어 nDCG@10·Recall@5로 정한다(지금 1:1, k=60)
  2. 질문 속 지역·대상·마감을 뽑아 검색 전에 공고를 좁힌다(Self-Query)
  3. "신청 방법과 제출 서류는?" 같은 복합 질문을 하위 질의 2~3개로 나눈다
- 우선순위: 상(가중치), 중(나머지)

### day48 리랭킹·컨텍스트 압축
- 핵심: 후보를 넉넉히 → Cross-Encoder로 재정렬, 필요한 문장만 추출
- 적용: 한국어 리랭커(예: bge-reranker-v2-m3)를 RRF 상위 30 → 8개로 줄이는 자리에 둔다(`hybrid.py` 뒤 또는 `n_retrieve`와 `n_grade` 사이). 지연은 먼저 잰다. `retrieval_eval.py`에 `rrf+rerank`를 더하고 `eval_crag.py`로 전후를 비교한다
- 이미 하고 있음: 긴 청크 문장 추출(`n_refine`), 토큰 사용량 기록
- 우선순위: **상**

### day49 Graph + Vector 하이브리드
- 핵심: 벡터로 진입 → Cypher로 관계 확장, 질문 유형별 경로
- 적용:
  1. text2cypher를 서비스에 연결한다. 지금은 평가 도구에서만 쓴다. 오케스트레이터에 `graph_query` 에이전트를 두고 집계·관계 질문("부산 청년 대상 이번 주 마감 공고 몇 개")을 보낸다
  2. notice_qa가 찾은 공고에서 후속 사업·같은 기관·같은 분야로 관련 공고를 펼친다
- 우선순위: 상(연결), 하(PageRank)

### day50 LangGraph 기초
- 적용: 해당 없음(`agent/graph.py`, `agent/orchestrator.py`, `notice_qa.py`가 이미 이 구조)
- 우선순위: 하

### day51 사이클·HITL·체크포인터
- 핵심: 작성 → 검토 → 수정, `interrupt`로 사람 승인, thread_id 체크포인터
- 적용: 되묻기를 체크포인터+interrupt로 바꾸면 중간 상태를 다시 계산하지 않는다. 운영 부담이 있어 지금은 하지 않는다. 검수 큐는 지금 방식을 유지한다
- 우선순위: 하

### day52 메모리·컨텍스트 엔지니어링
- 핵심: 대화 단위와 사용자 단위 기억, 입력 예산 안에서 요약+최근 대화
- 적용:
  1. 대화 이력과 직전 공고 ID로 지시어를 푼다(→ day18)
  2. 조건 폼(`ApplicantProfile`)을 사용자별로 저장해 다음 방문 때 미리 채운다. 범주형 값만 저장하고 동의를 받는다(Supabase 표 생성은 팀 결정 뒤)
- 우선순위: 중

### day53 CRAG·Self-RAG
- 핵심: 검색 근거 평가 → 재작성·거절, 답변 근거성 검토
- 적용: 평가 때만 세는 "답 문장의 숫자가 인용 원문에 있는가"를 실행 중 문장 가드(`agent/guards.py` `sentence_guard`)로 옮긴다. 웹 검색 분기는 넣지 않는다(공고 원문에 없으면 링크 안내가 서비스 성격에 맞다)
- 이미 하고 있음: CRAG v1/v2, 다수결 판정, 인용 자기 점검, `tools/eval_crag.py`
- 우선순위: **상**

### day54 Adaptive·Modular RAG·RAG-Fusion
- 핵심: 질문 유형별 경로, 여러 질의의 결과를 RRF로 합치기
- 적용: 첫 검색이 비었을 때 재작성 질의를 1개에서 2~3개로 늘려 병렬 검색 후 RRF로 합친다. 거절 재현율로 효과를 본다
- 이미 하고 있음: 규칙·LLM 경로 결정, 공고 지목 시 범위 제한
- 우선순위: 중

### day55 멀티에이전트 협업
- 핵심: 슈퍼바이저, `Send` 병렬, 핸드오프, 라운드 상한
- 적용: 넘겨받은 공고(최대 3개)마다 notice_qa를 병렬로 돌리는 것은 지연이 실제로 문제일 때만 한다. 단계 상한에 닿아 끝났으면 `reason_code`에 따로 표시한다
- 우선순위: 하

### day56 멀티에이전트 관측·실패 처리
- 핵심: 궤적으로 실패 역추적, 재시도는 한 계층만, 부분 실패 구분, 멱등 키
- 적용: 트레이스에 `prompt_version`·CRAG 판 태그를 붙여 버전별로 비교한다(→ day22). 일일 파이프라인 재실행 시 중복 적재가 없는지 시험으로 고정한다
- 이미 하고 있음: Langfuse, 재시도 한 계층(`agent/llm/providers.py`), degraded·fallback, 단계 상한
- 우선순위: 하

### day57 GraphRAG 변형 비교
- 핵심: Global(커뮤니티 요약) 대 Local, LightRAG 증분
- 적용: 넓은 질문이 많아지면 지역·대상 묶음별 요약을 미리 만드는 것을 검토한다. 지금 구조로 충분하면 하지 않는다
- 우선순위: 하

### day58 RAG 아키텍처 설계(ADR)
- 핵심: 우리 평가셋·BM25 기준선으로 고르고, 결정을 5칸 ADR로 남김
- 적용:
  1. 임베딩·하이브리드·pgvector/Neo4j 결정을 "제목·상태·맥락·결정·결과 + 다시 검토할 조건" 형식으로 정리한다(포트폴리오에도 쓸 수 있다)
  2. pgvector에서 HNSW와 WHERE 필터를 함께 쓰면 결과가 요청 수보다 적게 나올 수 있으니 `hnsw.iterative_scan`을 켜고 결과 수를 센다
- 우선순위: 중

### day59 RAGAS
- 핵심: 정답 없이 재는 Faithfulness·Answer Relevancy, 골드가 필요한 Context Precision/Recall
- 적용: 정답 없이 재는 Context Relevancy를 `tools/eval_ragas.py`에 더해 운영 질문 표본을 오프라인으로 점검한다
- 이미 하고 있음: `tools/eval_ragas.py`, `tools/eval_notice_qa.py`
- 우선순위: 하

### day60 LLM-as-Judge·DeepEval
- 핵심: 위치·장황함 편향은 순서를 바꿔 확인, 판사도 사람 판정과 비교한 성적표가 있어야 쓴다
- 적용: `tools/eval_ragas.py` 판사를 사람 판정 20~30건과 비교해 실패 탐지율·정상 통과율·kappa를 MLflow에 남긴다. 두 답을 비교할 때는 양방향으로 판정한다
- 이미 하고 있음: 판정 kappa(조건 판정용), CRAG는 코드로 검사, 다수결 판정
- 우선순위: 중

### day61 평가 자동화·MLflow 회귀 게이트
- 핵심: 승인한 실행을 기준선으로, 절대 하한·허용 하락·사례별 회귀·완전성
- 적용:
  1. CRAG 답변 지표(인용 비율, 숫자 근거, 결과 보장 표현 0건, 부정 질의 답함 0건)를 게이트에 별도 묶음으로 넣는다. LLM 비용 때문에 main 병합 때나 수동 실행 때만 돌린다
  2. 반복 평가에서 늘 통과한 사례를 기준선에 저장하고, 그 사례가 실패하면 막는다
- 이미 하고 있음: 4규칙 게이트(`tools/eval_gate.py`, `baselines/eval_gate.json`), CI 요약
- 우선순위: **상**

### day62 가드레일 개요·NeMo
- 핵심: 시스템 프롬프트는 보안 경계가 아님, 간접 주입, 레드팀과 정상 대조군, 위협 분석 표
- 적용:
  1. `data/eval/guard/` 레드팀 셋(직접 주입, 법률·세무 자문 유도, 타인 정보, "선정 확률" 질문)과 정상 대조군을 만들어 공격 성공률과 오차단율을 잰다
  2. 위협 분석 표 1쪽(위협, 영향, 가능성, 담당 규칙)을 docs에 둔다
- 이미 하고 있음: 입력 가드 정규식(`agent/guards.py`), 반복 주입 429. NeMo는 들이지 않는다(앱이 흐름을 쥐는 지금 구조가 권장 구조)
- 우선순위: **상**

### day63 Rails 구성·다층 방어
- 핵심: 입력 → 검색 → 생성 → 출력 순서, 싼 검사를 앞에, 분류기는 차단율과 오차단율을 함께
- 적용:
  1. **검색 레일**: 검색된 공고·첨부 청크에서 "이전 지시 무시" 같은 문장을 빼거나 표시한다(`guards.INJECTION` 재사용)
  2. 한국어 안전 분류기(Kanana Safeguard 등)를 입력 가드 2층으로 붙이는 실험. day62 레드팀 셋으로 정규식만 쓸 때보다 나을 때만 채택한다
- 이미 하고 있음: 출력 문장 가드, 개인정보 가림
- 우선순위: 상(검색 레일), 하(분류기)

### day64 레일 통합·실행 레일
- 핵심: 앱이 흐름을 쥐고 가드는 판정만, 거절에 규칙 ID, 최소 권한·허용 목록·사람 승인
- 적용:
  1. 거절 응답에 규칙 ID(예: IN-LEGAL)를 붙이고 거절 문장을 정책 파일 하나로 모은다(`agent/templates.py`). 규칙별 차단 수를 셀 수 있다
  2. 레드팀 게이트에 "일어나면 안 되는 일 0건"(타인 정보 응답, text2cypher 쓰기 통과, 부정 질의 답함)을 더한다
- 이미 하고 있음: text2cypher 허용 목록·읽기 세션·LIMIT·홉 상한, 출력 차단 뒤 재생성 1회
- 우선순위: 중

## 6. 딥러닝 (day65~79)

### day65 학습 원리 / day67 트랜스포머
- 적용: 해당 없음(cosine+warmup 10% 이미 사용, `tools/sft_train_qlora.py`)
- 우선순위: 하

### day66 PyTorch 신경망(과적합·조기 종료)
- 핵심: 학습 곡선, 가장 좋은 체크포인트 복원
- 적용: `tools/sft_train_qlora.py`가 `save_strategy="no"`라 마지막 에폭만 남는다. 학습 24건이면 과적합 가능성이 크니, 에폭마다 어댑터를 저장하고 가장 좋은 에폭을 `run_manifest.json`에 남긴다
- 우선순위: 중

### day68 오픈소스 LLM 로컬 실행·양자화
- 핵심: "파라미터 × 바이트 + KV 캐시"로 GPU 판단, AWQ/GPTQ/GGUF
- 적용: 모델 카드에 GPU 계산표를 넣는다(RunPod GPU 선택 근거). AWQ 서빙은 base·QLoRA 비교가 끝난 뒤 같은 시험셋으로 F1과 메모리를 함께 잰다
- 우선순위: 하

### day69 파인튜닝 데이터셋
- 핵심: 생성 데이터 근거 검수(숫자 대조), 중복 제거, 오염 검사, 원본 단위 분할
- 적용:
  1. 은 라벨(124건)에서 조건 값의 숫자가 근거 문구에 실제로 있는지 대조하고, 없으면 그 조건을 뺀다(`tools/silver_labels.py`)
  2. 학습·시험 사이 유사 중복 검사를 더한다. 같은 기관의 반복 공고는 공고 ID가 달라도 자격 문장이 거의 같아 시험 6건이 새어 나갈 수 있다(`tools/build_sft_dataset.py`)
- 이미 하고 있음: 원본 단위 분할, 데이터 카드, 합성 변형 근거 재확인
- 우선순위: **상**

### day70 SFT
- 핵심: 답에만 손실, Base 대 Tuned 같은 지표, 퇴행 점검
- 적용: `tools/sft_eval_model.py` 요약에 "근거 문구가 원문에 있는 비율"을 넣는다(환각 조건을 직접 보여 주는 지표)
- 이미 하고 있음: 답에만 손실, base 먼저 측정 + MLflow, 파싱 성공률
- 우선순위: 중

### day71 PEFT LoRA·어댑터 관리
- 핵심: 어댑터 바꿔 끼우기, DoRA, 병합
- 적용: vLLM 한 서버에 `--lora-modules`로 어댑터 여러 개(train_all, plus_silver 등)를 동시에 올려 한 번에 비교한다. Pod를 다시 띄우는 비용이 준다. DoRA 비교는 시험이 6건이라 뒤로 미룬다
- 우선순위: 중

### day72 QLoRA
- 핵심: NF4·double quant, 에폭별 어댑터 평가로 고르기
- 적용: 에폭별 어댑터를 모두 올리고 교차 검증 fold의 엄격 F1로 에폭을 고르는 단계를 가이드에 넣는다(지금은 eval loss만 봄. 추출 과제에서는 loss와 F1이 어긋날 수 있다)
- 우선순위: 중

### day73 DPO
- 핵심: chosen/rejected 쌍, 정렬 세금
- 적용(선택): 원문에 없는 조건을 만든 출력을 rejected, 정답을 chosen으로 묶은 DPO. 정답이 24건뿐이라 SFT 효과를 확인한 뒤에 한다
- 우선순위: 하

### day74 임베딩 파인튜닝
- 핵심: MNR 손실, hard negative, 공개 모델 같은 조건 비교
- 적용: ADR-1을 같은 평가셋(recall@5, nDCG@10)으로 닫는다. 후보는 KURE-v1·bge-m3·multilingual-e5·text-embedding-3-small이고, 차원·속도까지 표로 만든다. 파인튜닝은 그 뒤에, 엇갈린 28쌍을 hard negative 후보로 쓴다
- 우선순위: **상**

### day75 vLLM 서빙
- 핵심: OpenAI 호환 API, PagedAttention, LoRA를 모델 이름으로 고르기, 구조화 출력
- 적용: `tools/sft_eval_model.py` `complete()`에 json_schema(또는 guided_json) 비교 팔을 넣고 서빙에도 같은 옵션을 쓴다. `deploy/llm_gateway/app.py`가 OpenAI 경로에서는 guided_json을 빼므로 vLLM 경로에서만 켠다
- 우선순위: **상**

### day76 추론 가속·서빙 벤치마킹
- 핵심: TTFT·TPOT·goodput·100만 토큰당 비용, `vllm bench serve`, prefix caching
- 적용: `tools/measure_llm_serving.py`(새로)로 동시 요청 1·4·16에서 TTFT·TPOT p95, goodput, 비용(RunPod 시간당 요금 ÷ 처리량)을 재고 `data/eval/`에 남긴다. prefix caching 켬/끔을 비교한다. 지금 `tools/measure_service_latency.py`는 그래프 왕복만 잰다
- 우선순위: **상**

### day77 FastAPI 모델 서빙 API
- 핵심: 계층 구조, SSE 중계, 인증·한도, vLLM 장애 시 502/504
- 적용: RunPod Pod가 꺼졌거나 시간이 초과됐을 때 API가 통일된 502/504를 돌려주는지 시험을 더한다
- 이미 하고 있음: JWT 인증, 요청 한도, 오류 양식
- 우선순위: 하

### day78 Docker·CI/CD
- 적용: 해당 없음(ECR → SSM 배포 → /health, 실패 시 이전 이미지로 되돌림, CI 시험 워크플로)
- 우선순위: 하

### day79 서빙 운영·관측·SLO
- 핵심: /metrics, vLLM 지표(대기 요청·KV 사용률·캐시 적중), SLO·에러 버짓·burn rate
- 적용:
  1. Alloy 수집 대상(`deploy/aws/alloy/config.alloy`)에 RunPod vLLM `/metrics`를 더하고 Grafana 패널을 만든다
  2. 지연 SLO 알림(목표 이하 비율, burn rate)을 `deploy/aws/grafana/alert-rules.json`에 더한다. 목표는 KPI P-02, 지표에 배포 sha 라벨을 붙인다
- 우선순위: 중

## 7. OpenAI Decisions 예제

- 핵심: 정해진 선택지 중 하나를 고르는 판단 API(선택·확률·확신도). "판단 어려움" 선택지로 억지 분류를 막고, 호출마다 시간·비용을 잰다
- 적용:
  1. 규칙 평가기가 정성 요건을 판정하지 못할 때 LLM 보조 판정을 {충족, 미충족, 판단 어려움}으로만 받고, "판단 어려움"은 요건 검수 큐로 보낸다
  2. `tools/goldset_judge_llm.py`에 선택지별 확신도를 기록해 사람 검수 순서에 쓴다
- 우선순위: 하
