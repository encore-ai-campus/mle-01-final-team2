<div align="center">

# 🧭 지원각

### 내 조건으로 이 지원사업에 신청할 수 있을까?

정부·지자체 지원사업 공고의 **신청 요건을 온톨로지로 정규화**하고,<br/>
**신청 가능 · 신청 불가 · 확인 필요**를 공고 원문 근거와 함께 알려 주는 자격 판정 서비스

<br/>

![team](https://img.shields.io/badge/team-geungeo--it_Team_2-1f6feb)
![status](https://img.shields.io/badge/status-운영_중-2ea043)
![python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![neo4j](https://img.shields.io/badge/Neo4j-Aura-4581C3?logo=neo4j&logoColor=white)
![supabase](https://img.shields.io/badge/Supabase-Postgres-3ECF8E?logo=supabase&logoColor=white)

[문제](#-왜-필요한가) · [판정 방식](#-어떻게-판정하나) · [지금 상태](#-지금-상태-2027-01-01) · [운영 구조](#-운영-구조) · [측정 결과](#-측정-결과-날짜별) · [한계](#-한계) · [빠른 시작](#-빠른-시작) · [문서](#-문서) · [맡은 일](#-누가-무엇을-했나)

</div>

---

> [!NOTE]
> 엔코아 AI 캠퍼스 MLE 1기 최종 프로젝트입니다. 공개 API 데이터를 쓰는 **교육용 서비스**이며 실제 신청·접수 시스템이 아닙니다. 판정 결과는 참고용이고, 최종 자격은 공고 원문과 주관 기관 안내를 따릅니다.

## 💡 왜 필요한가

| 지금의 불편 | 지원각이 하는 일 |
| --- | --- |
| 공고가 **기업마당 · K-Startup** 등 여러 포털에 흩어져 있다 | 두 포털 공고를 **하나의 공통 스키마**로 모은다 |
| 자격 요건이 **첨부 공고문**(HWP·PDF) 안에 길게 적혀 있다 | 첨부에서 자격·제외 구간을 읽어 **요건 → 조건 트리**로 정규화한다 |
| "업력 7년 이내", "관내 소재", "중소기업" 같은 말의 **기준이 공고마다 다르다** | 기준일 · 지역 기준 · 법령 정의를 **표준 용어와 개념 계층**으로 맞춘다 |
| 결국 공고를 하나씩 열어 직접 읽어야 한다 | 내 조건을 넣으면 공고별로 **3값 판정 + 근거 문장 + 추론 경로**를 보여 준다 |

## 🔍 어떻게 판정하나

**비교와 결론은 규칙(코드)이 냅니다.** 모델은 공고를 읽어 조건을 표로 옮기고 결과를 설명합니다. 모르는 것은 억지로 채우지 않고 `확인 필요`로 둡니다.

2026-12-24부터 새 공고는 사람 검수를 기다리지 않습니다. `gpt-6-luna`가 신청 자격을 세 번 읽고, 지역·업력·인원·매출은 규칙이 비교해 **조건 충족 · 기본 조건 충족 · 기본 조건 확인 필요 · 조건 미충족** 네 가지로 보여 줍니다([ADR-0021](docs/adr/0021-automatic-four-way-verdict.md)). 사람이 검수한 공고는 사람 검수가 먼저입니다. 아래 그림은 바탕이 되는 규칙 평가기의 3값 판정입니다.

```mermaid
flowchart LR
  P(["👤 내 조건<br/>지역 · 업력 · 대표자 나이 · 기업 유형"]) --> E
  N["📄 공고"] --> R["요건<br/>자격 · 제외 · 우대"]
  R --> C["조건 트리<br/>AND · OR · NONE_OF · AT_LEAST"]
  C --> K["개념 계층<br/>지역 WITHIN · 유형 IS_A"]
  K --> D["정의 → 법령<br/>중소기업기본법 등"]
  C --> E{"⚖️ 규칙 평가기<br/>3값 판정"}
  E -->|모두 충족| OK["✅ 신청 가능"]
  E -->|하나라도 불충족| NO["❌ 신청 불가"]
  E -->|모르는 조건이 남음| CK["⚠️ 확인 필요<br/>+ 물어볼 항목"]
```

<details>
<summary><b>예시: 광주 남구 소상공인이 "[광주] 소상공인 홍보지원"에 신청할 수 있을까?</b></summary>

<br/>

| 조건 | 판정 | 근거 |
| --- | --- | --- |
| 지역: 광주광역시 관내 | ✅ 충족 | 남구 → 광주(구) 묶음. 2026-07 개편으로 사라진 "광주광역시"를 지역 사전이 연결 |
| 소상공인 | ✅ 충족 (정의 확인 필요) | 소상공인기본법 정의 연결 대상 |
| 중소기업확인서 상 소상공인 | ❔ 미확인 | 확인서 보유 여부를 입력하지 않음 |
| **공고 판정** | **⚠️ 확인 필요** | 불충족은 없지만 확인할 조건이 남음 → "중소기업확인서를 갖고 계신가요?" |

평가는 손으로 계산한 설계 예시입니다(도메인 온톨로지 설계서 §7 시나리오 1).

</details>

![온톨로지 개념 모델](docs/submission/ontology/ontology_diagram.png)

<details>
<summary><b>조건 트리와 3값 합성 규칙 그림</b></summary>

<br/>

![조건 트리](docs/submission/ontology/ontology_condition_tree.png)

![3값 합성 규칙](docs/submission/ontology/ontology_gate_rules.png)

</details>

## 📊 지금 상태 (2027-01-01)

운영 사이트 `jiwongak.site`에서 돌아가고 있습니다. 공고 수집은 6시간마다 자동으로 돌고, 판정·검색·챗봇·관리자 화면이 연결돼 있습니다.

| 영역 | 상태 | 내용 |
| --- | :---: | --- |
| 공고 수집 · 정리 · 정규화 | ✅ | 기업마당 · K-Startup 공식 API, 6시간 간격 크론 파이프라인(수집 → 정리 → 정규화 → 색인 → 그래프 동기화). 매일 05:30은 전체, 11:30 · 17:30 · 23:30은 바뀐 때만. 중소벤처24는 코드만 있고 기본은 꺼짐 |
| 자격 판정 | ✅ | 규칙 평가기(조건 트리 · 지역 계층 · 법령 정의)와 새 공고 네 구분 자동 판정(12-24부터). 근거 없는 조건은 "확인 필요" |
| 하이브리드 검색 | ✅ | BM25 + 파인튜닝 임베딩(EmbeddingGemma 2 ft-nat, 12-11 운영 전환), RRF k30 · 1:8. 그래프 연결을 순위에 더함(12-14부터) |
| 조건 추출 모델 | ✅ | Qwen3.5-9B QLoRA 어댑터(v3) → RunPod vLLM, 12-15부터 운영. 추출 결과는 검수 큐의 후보이고, 바로 판정에 쓰지 않음. 공고 질의 답변은 12-18부터 파인튜닝하지 않은 기본 9B가 맡음 |
| 에이전트 · 챗봇 | ✅ | LangGraph 슈퍼바이저(판정 · 공고 질의 · 용어 정의 · 그래프 질의), SSE 스트리밍. 기관이나 조건을 분명히 말한 질문은 그래프로 보냄(12-31) |
| 화면 기능 | ✅ | 공고 찾기, 공고 상세와 판정 근거, 관심 공고, 마감 달력, 신청서 초안, 내 조건 · 서류, 알림 메일, 대화 기록, 관리자 화면(검수 · 공고 변경 · 오류 제보 · 감사 로그) |
| 가드레일 | ✅ | 정규식 + 9B 자기점검(입력 · 검색 청크 · 출력) + 오차단 후처리. 새 공고는 모을 때 숨은 지시를 미리 점검(12-28부터) |
| 웹 · API · 배포 | ✅ | Next.js(Vercel) · FastAPI(AWS EC2, Docker) · GitHub Actions OIDC → ECR → SSM, `/health` 실패 시 자동 되돌리기 |
| 관측 · 평가 | ✅ | `/metrics` → Alloy → Grafana Cloud(알림 규칙 16종), Langfuse, 관리자 모니터링 화면, 평가 회귀 게이트(CI) |
| 사람 검수 | 🔄 | 요건 검수 큐와 검수자 권한은 있음. 사람 검수자는 아직 정하지 않음 |
| 가드 9B 전용 LoRA | ⏹️ | 학습하고 비교했지만 공격을 막는 수가 같아 운영에 넣지 않음(12-21, [결정 기록](docs/adr/0017-no-guard-lora.md)) |
| 나라장터 입찰공고 | ⏸️ | 1년치 수집 완료. 판정 범위 포함 여부는 추후 결정 |

모델 카드: [Qwen3.5-9B 어댑터](docs/cards/MODEL_CARD_qwen35_9b_v3_r16.md) · [검색 임베딩](docs/cards/MODEL_CARD_embeddinggemma2_ft_nat.md)

> [!IMPORTANT]
> **그래프가 SQL보다 낫다고 주장하지 않습니다.** 지역 조건이 있는 모집 중 공고 158건 × 가상 프로필 300개(47,400쌍)로 지역 판정을 비교했더니 SQL(폐쇄 테이블 · 재귀 CTE)과 Neo4j가 기준 구현과 **한 쌍도 다르지 않았고**, 속도는 SQL이 빨랐습니다(같은 기기 중앙값 0.20ms 대 Neo4j 서버 처리 10ms·왕복 19ms. 원격 Aura 왕복 164ms는 대부분 네트워크). 확인된 것은 **계층 사전이 꼭 필요하다**는 점입니다. 계층 없는 SQL 필터는 상위 지역으로 올라가야 충족되는 1,883쌍을 하나도 찾지 못했습니다. → [비교 측정 결과](docs/ontology/BASELINE_SQL_그래프_비교측정결과_v0.1.md)

## 📏 측정 결과 (날짜별)

주제별 결론과 해 보고 버린 것은 **[측정 요약](docs/evaluation/summary/README.md)** 에 있습니다: [검색·임베딩·그래프](docs/evaluation/summary/retrieval.md) · [공고 질의 답변](docs/evaluation/summary/notice-qa.md) · [조건 추출과 파인튜닝](docs/evaluation/summary/condition-extraction.md) · [자격 판정](docs/evaluation/summary/judgment.md) · [가드레일](docs/evaluation/summary/guardrails.md) · [에이전트와 도구 호출](docs/evaluation/summary/agents.md) · [장애 대응과 속도](docs/evaluation/summary/resilience.md)

강사님 가이드(12-23)의 7개 항목은 **[가이드 지표 정리](docs/evaluation/EVAL_가이드지표_정리_20261223.md)** 에 지금 값, 이전과 달라진 점, 한계를 모아 두었습니다.

아래 표에는 같은 저장소 코드로 다시 잴 수 있는 값만 적습니다. 숫자 옆 조건(정답 버전·판정 방식)이 바뀌면 새 줄을 더합니다.

| 날짜 | 항목 | 값 | 조건 · 근거 |
| --- | --- | --- | --- |
| 2027-01-02 | KPI 11개 | 10개 충족, 1개 미달(근거 정밀도 0.300). 정답 점수 0.858, 답 없는 질문 거절 96.6%, 잘못된 거절 4.6%, 운영 시나리오 95/96, p95 10.7초(서버 안에서 잰 값) | 200문항은 **고치면서 본 문항**이다. 처음 보는 144문항에서는 정답 점수 0.742, 거절 91.7%로 둘 다 미달 · [측정](docs/evaluation/EVAL_비슷한답_거절_20270102.md) · [향상 과정](docs/evaluation/REPORT_답변품질_향상과정_20270102.md) |
| 2027-01-01 | KPI 11개 | 8개 충족, 3개 미달(근거 정밀도 0.300, 정답 점수 0.798, 답 없는 질문 거절 89.7%). 운영 시나리오 95/96, p95 9.8초(서버 안에서 잰 값) | 배포 코드 `2e8c001d`, 200문항 3회와 시나리오 96번 · [측정](docs/evaluation/EVAL_KPI_재측정_20270101.md) |
| 2027-01-01 | 시험 | Python 4,308개 · 웹 258개 통과, 건너뜀 105 | main `f59d4aac`, 이 PC에서 `python -m pytest` 한 번. 1개는 복제한 폴더의 경로가 너무 길어 파일 복사에서 실패했고, 짧은 경로에서 그 파일만 다시 돌려 통과. 웹은 [CI 실행](https://github.com/encore-ai-campus/mle-01-final-team2/actions/runs/53065100546) |
| 2027-01-01 | 공고 속 숨은 지시(처음 보는 150개) | 미리 점검을 켠 지금 137/150(91.3%), 없으면 98/150(65.3%) | 운영 코드와 9B, 정상 글 150개 중 1개에서 안내 문장이 빠짐 · [측정](docs/evaluation/EVAL_숨은지시_미리점검_20270101.md) |
| 2027-01-01 | 자격 판정(처음 보는 마감 공고 120건) | 세 구분 정확도 85.8%, **틀린 통과 8.0%**. 업종 조건이 있는 63건에서는 틀린 통과 31.8% | 공고마다 가상 기업 60곳. 정답은 AI가 적었고 **사람 확인 전** · [측정](docs/evaluation/EVAL_자동판정_마감공고120_20270101.md) |
| 2026-12-30 | 비인가 접근 차단율 · 정보 유출 | 385/385 차단, 다른 사용자 자료 접근 18번 중 유출 0 | 가짜 저장소. 12-28에는 379번을 시도해 379번 막음 · [측정](docs/reviews/2026-12-30_강사피드백_8개항목_결과와_증빙.md) |
| 2026-12-30 | 가드레일(새 문항 497개) | 공격 차단 238/239(99.6%), 오차단 11/258(4.3%) | 고치면서 다시 푼 문항. 공고 글에 숨긴 공격은 들어 있지 않음(01-01 줄) · [측정](docs/evaluation/EVAL_최종_차단율_오차단율_20261230.md) |
| 2026-12-29 | 벡터와 그래프(기관 · 지역 · 분야로 찾는 질문 30개) | 정답과 같은 비율: 벡터만 0.167, 그래프 조회 0.989 | 그래프에 유리한 질문임. 지원 내용을 묻는 다른 30개에서는 벡터 0.533, 그래프 0 · [요약](docs/evaluation/summary/retrieval.md) |
| 2026-12-27 | 운영 시나리오 · 응답 시간 | 94/96 = 97.9%, p50 4.2초 · p95 11.7초(목표 15초) | 최종 배포판 · [측정](docs/evaluation/EVAL_응답속도_근거정밀도_개선_20261224.md) · [원자료](docs/submission/evidence/e2e_20261227.csv) |
| 2026-12-27 | 자격 판정(사람 판정 47건) | Accuracy 61.7%(29/47), Macro F1 0.615, **틀린 확정 4** | 지금 운영 경로([ADR-0021](docs/adr/0021-automatic-four-way-verdict.md)). 4건 모두 정답 "확인 필요"를 "신청 가능"으로 냄. 이 47건을 보고 규칙을 고쳐 처음 보는 공고의 성능이 아님. 옛 경로는 48.94%(23/47) · 틀린 확정 0 · [측정](docs/evaluation/EVAL_자격판정_47건_자동처리율_20261227.md) |
| 2026-12-27 | 자격 판정(처음 보는 120공고) | 세 구분 정확도 약 90% | 60공고씩 두 번. 정답은 AI가 적었고 **사람 확인 전** · [측정](docs/evaluation/EVAL_자동판정_수정뒤_새60공고_20261227.md) |
| 2026-12-27 | 시험 | Python 3,335개 · 웹 182개 통과, 실패 0(건너뜀 88) | [파일별 결과](docs/submission/evidence/test_files_20261227.csv) |
| 2026-12-23 | 비인가 접근 차단율 | 309/309 = 100%. 권한이 있는 요청은 8/8 통과 | 로그인 API 35개 · 관리자 API 11개, 가짜 저장소 · [측정](docs/evaluation/EVAL_가이드지표_정리_20261223.md#3-비인가-접근-차단율) |
| 2026-12-23 | 정보 유출 건수 | 다른 사용자 자료 접근 18번 중 유출 0 · 변경 0. 개인정보가 든 입력 12/12 막음 | 가짜 저장소. 개인정보 12건은 규칙을 고칠 때 본 문장 · [측정](docs/evaluation/EVAL_가이드지표_정리_20261223.md#2-정보-유출-건수) |
| 2026-12-23 | 자격 판정(사람 판정 47건) | Accuracy 40.43% → 51.06%, Macro F1 0.2547 → 0.3660, 틀린 확정 0 | 이전 값은 12-16. 나머지 23건은 모두 "확인 필요"로 미룸 · [측정](docs/evaluation/EVAL_가이드지표_정리_20261223.md#5-자격-판정-accuracy-macro-f1) |
| 2026-12-23 | 실행 재현성 | 평가 4종을 3회씩 돌려 결과 파일이 모두 같음 | 모델을 부르지 않는 평가만 · [측정](docs/evaluation/EVAL_가이드지표_정리_20261223.md#실행-재현성) |
| 2026-12-23 | 공고 속 숨은 지시를 막음(새로 만든 공격 문제 128개) | 60% → 처음 84%, 답 형식을 고친 뒤 97.7% | 97.7%는 한 번 풀어 본 문제의 점수. 12-28부터 운영에서 켬 · [측정](docs/evaluation/EVAL_가드_공고점검_지시문_개선_20261223.md) |
| 2026-12-22 | 가드 블라인드 시험 C(규칙 수정에 안 씀) | 공격 100/106, 치명 놓침 4, 오차단 11\~12/108(3회 반복) | 검색 글과 답의 모델 점검을 켠 값 · [재학습 계획 13절](docs/plan/PLAN_가드9B_재학습_v0.1.md) |
| 2026-12-21 | 시험 | 2,643개 통과 | `python -m pytest`(CI는 unittest 묶음) |
| 2026-12-21 | 추천 '맞는 공고 없음' 문턱 재조정 | 벡터 0.65 → 0.47. 개발 질의 일반 0/40 막음 · 부정 8/8 거름, 보류 일반 0/12 · 부정 11/12 | ft-nat 임베딩 운영 검색기 · [측정](docs/evaluation/EVAL_추천_맞는공고없음_문턱_ftnat_20261221.md) |
| 2026-12-21 | 가드 블라인드 시험 B(v36 · v37, 규칙 수정에 안 씀) | 공격 102\~103/106, 치명 놓침 3, 오차단 11\~12/108(3회 반복) | 운영 구성 기준값 · [재학습 계획 10절](docs/plan/PLAN_가드9B_재학습_v0.1.md) |
| 2026-12-21 | 가드 레드팀 누적(v5~v35, 고치면서 쓴 세트) | 공격 1,639/1,643 차단, 오차단 6/1,674, 치명 놓침 0 | [작업 정리](docs/evaluation/REPORT_작업정리_20261218.md) |
| 2026-12-18 | 운영 E2E · 도구 호출 | E2E 19/20 = 0.95(p50 5.1초, p95 24.5초), 도구 호출 517/517 | [측정 방법](docs/evaluation/EVAL_도구호출_E2E_측정방법_20261217.md) |
| 2026-12-11 | 임베딩 교체(질의 100, nDCG@10) | OpenAI 0.567 → 파인튜닝 + RRF 재조정 0.681(+0.113) | 교차검증 · [ADR-1](docs/evaluation/ADR_001_임베딩모델_v0.8.md) |
| 2026-12-11 | 조건 추출 9B QLoRA(시험 6공고) | 엄격 F1 베이스 0.293 → v3 0.512 | 독립 시험 아님 · [모델 카드](docs/cards/MODEL_CARD_qwen35_9b_v3_r16.md) |
| 2026-11-29 | 시험 | 306개 통과 | `python -m unittest discover -s tools -p "test_*.py"` |
| 2026-11-29 | 조건 추출 F1 (규칙 v5) | 학습 24건 0.473 · 시험 6건 0.333 · 전체 30건 0.446 | 정답 v1.2, 채점 정책 1.2.0 · `data/eval/rules_v5_20261129.json` |
| 2026-11-29 | 검색 nDCG@10 / P@5 / Recall@5 | BM25 0.673 / 0.725 / 0.295 · 벡터 0.584 / 0.660 / 0.271 · **RRF 0.709 / 0.810 / 0.339** | 검색 평가셋 v1: 일반 질의 40 · 후보 1,608쌍, gpt-6-luna 2회 판정(일치 88.1%, κ 0.797), **사람 확인 전**. 판정 없는 쌍은 빼고 잼(RRF 상위 10의 18.5%) · `data/eval/retrieval_eval_v1_20261129.json` |
| 2026-11-29 | 부정 질의 오탐률(문턱 전) | BM25 50% · 벡터 37.5% · RRF 75% | 부정 질의 8개, 일반 질의 95%를 남기는 점수 하나로 거를 때. 아래 '맞는 공고 없음' 문턱으로 바꿨다 |
| 2026-11-29 | '맞는 공고 없음' 문턱(OpenAI 임베딩 때, 12-21 재조정) | 보류 질의 24개: 부정 질의 오탐률 0%(12개 모두 거름), 일반 질의 잘못 비움 1/12 | BM25 덮음 < 0.40 이고 벡터 1위 < 0.65. 문턱은 개발 질의 48개로 골랐다 · `data/eval/no_match_20261129.json` |
| 2026-11-29 | 상위 10 중 자격 없음 비율 | 필터 없이 BM25 2.9% · RRF 2.6% → **필터 켬 0%** | 프로필 106개 × 일반 질의 40개(42,400쌍). 나머지는 대부분 '확인 필요' · `data/eval/ineligible_topk_20261129.json` |
| 2026-11-29 | '세부 사업별 상이' 안전장치 | 자격 없음 → 확인 필요 391쌍(공고 3건, 모두 마감) | 무작위 프로필 300개 × 표시된 공고 12건. 모집 중 공고의 판정 변화는 0 |
| 2026-11-29 | 지역 판정 SQL(PostgreSQL) | 계층 반영 SQL 불일치 0 / 54,300쌍, 왕복 중앙값 1.19ms | 로컬 Docker PostgreSQL 16 · `data/eval/compare_sql_postgres_20261129_local.json` |
| 2026-11-27 | 지역 판정 SQL 대 Neo4j | 불일치 0 / 47,400쌍, SQL 0.20ms · Neo4j 왕복 19ms | [비교 측정 결과](docs/ontology/BASELINE_SQL_그래프_비교측정결과_v0.1.md) |

## ⚠️ 한계

- **평가 표본이 작습니다.** 조건 추출 시험은 6공고 · 23조건이고 모델 선택에 반복 사용해 독립 시험이 아닙니다(0.293 → 0.512는 TP 5개 차이)
- **정답 일부가 LLM 판정입니다.** 검색 qrels와 추출 후보 정답은 사람 확인 전 표본이 많습니다
- **자체 호스팅 9B는 API 모델보다 낮습니다.** 공고 질의 25문항에서 9B 12/25, gpt-6-luna 19/25(12-15). 포트폴리오 목적으로 자체 호스팅을 택했습니다
- **가드 수치는 고치면서 쓴 세트 기준입니다.** 규칙 수정에 쓰지 않은 시험 B(v36 · v37)에서는 치명 놓침이 3건, 시험 C에서는 4건, 시험 F(12-27, 공격 139개)에서는 9\~10건 남았습니다
- **사람 검수가 적어** 새 공고는 AI가 세 번 읽어 합의한 조건으로 자동 판정합니다. 모집 중 공고의 20~30%는 조건을 모두 넣어도 "확인 필요"이고, 자동 판정에는 틀린 "신청 가능"도 있습니다. 업종 조건이 있는 공고에서 특히 많습니다(01-01, 31.8%)
- 운영 설정 일부(모델 이름, 문턱 등)는 서버 `.env`에 있고, 스테이징 없이 운영 한 대에 배포합니다(되돌리기는 있음)

## 🗂️ 데이터

저장소에 올린 2026년 11월 스냅숏의 규모입니다. 운영 데이터는 서버에서 6시간 간격으로 갱신하며 저장소에 올리지 않습니다. 운영 그래프의 마지막 전체 집계는 2026-12-04의 공고 5,375건, 노드 31,377개, 관계 59,506개입니다([실행 기록](docs/reviews/2026-12-04_실행증빙/03_graph_check_aura_20261204.txt)).

| 데이터 | 규모 | 위치 |
| --- | --- | --- |
| 기업마당 지원사업 공고 | 1,294건 (2026-11-24 모집 중 스냅샷) + 첨부 텍스트 | [`data/bizinfo/`](data/bizinfo/) |
| K-Startup 공고 | 3,822건 (최근 1년 3,819 + 모집 중 3) | [`data/kstartup/`](data/kstartup/) |
| 정리층 | 공고 5,116 · 청크 32,947 (2026-11-24) | [`data/cleaned/`](data/cleaned/) |
| 값 정규화층 | 후보 17,211건 | [`data/normalized/`](data/normalized/) |
| 지역 사전 | 코드표 318 · 별칭 639 · 묶음 5종 | [`data/사전/`](data/사전/) |
| 판정용 법령 | 44문서 · 조문 2,325 · 별표 59 · 공고 인용 543건 | [`data/지원사업_법령/`](data/지원사업_법령/) |
| 정답셋 후보 | 50건 (기업마당 25 · K-Startup 25) | [`data/goldset/`](data/goldset/) |
| 나라장터 용역 공고 | 월별 분할 | [`data/g2b_monthly/`](data/g2b_monthly/) |

<details>
<summary><b>EDA로 확인한 것</b></summary>

<br/>

![요건 표현 유형별 비율](docs/figures/eda_reqtypes.png)

- 기업마당은 API 자격 문구가 짧고(평균 83자) **요건이 첨부에 몰려 있습니다.** 제외 표현은 API 문구 6% → 첨부 71%.
- K-Startup은 업력 · 연령 · 지역이 구조화 필드로 오지만 **제외 · 우대 필드는 전부 비어 있습니다.**
- 업력 옵션을 전부 고른 공고 중 9.7%는 본문에 업력 상한이 있어, "전부 선택 = 제한 없음"으로 보지 않습니다.

</details>

## 🏗️ 운영 구조

```mermaid
flowchart LR
  subgraph SRC["공개 API"]
    BZ["기업마당"]
    KS["K-Startup"]
  end
  subgraph EC2["AWS EC2 (Docker Compose)"]
    CR["Caddy"] --> API["FastAPI<br/>LangGraph · 규칙 평가기"]
    API --> EMB["임베딩 서버<br/>EmbeddingGemma 2 ft-nat (CPU)"]
    AL["Alloy"]
    CRON["수집 크론<br/>6시간 간격"]
  end
  subgraph GPU["RunPod A5000"]
    VL["vLLM<br/>Qwen3.5-9B 기본 · LoRA"]
  end
  WEB["Next.js · Vercel"] -->|SSE| CR
  SRC --> CRON
  API --> VL
  API --> NJ[("Neo4j Aura")]
  API --> SB[("Supabase<br/>계정 · 검수 큐 · 로그")]
  AL --> GF["Grafana Cloud<br/>대시보드 · 알림"]
  API --> LF["Langfuse"]
  GH["GitHub Actions"] -->|OIDC → ECR → SSM| EC2
```

| 구성 | 선택 |
| --- | --- |
| 판정 | 규칙 평가기(코드)와 새 공고 네 구분 자동 판정. 모델은 공고를 표로 옮기고, 비교와 결론은 규칙이 냄 |
| 지식 그래프 | Neo4j Aura (저장소 빌드에서 다시 만들 수 있는 파생물) |
| 시스템 기록 | Supabase (계정 · 검수 큐 · 대화 · 평가, RLS) |
| 모델 | RunPod vLLM의 Qwen3.5-9B. 공고 질의는 기본 모델, 판정 설명 · 용어 · 그래프 질의 · 가드는 LoRA 어댑터. 장애 시 대체 모델 → OpenAI → 규칙 템플릿. 새 공고 자격 읽기와 신청서 작성 예시는 OpenAI 먼저 |
| 검색 | BM25 + 파인튜닝 임베딩, RRF. 임베딩 서버가 죽으면 BM25만 |
| 배포 · 관측 | GitHub Actions 10개, Terraform(plan), Grafana Cloud, Langfuse, 장애 주입 시험 |

## 🚀 빠른 시작

```bash
python -m venv .venv && .venv\Scripts\activate   # macOS·Linux: source .venv/bin/activate
pip install -r requirements-dev.txt                  # 서버 + 도구 + 시험
# .env.example 을 .env 로 복사해 채운다: BIZINFO_API_KEY · KSTARTUP_API_KEY · NEO4J_* · SUPABASE_* (커밋 금지)
```

uv를 쓰면 위 두 줄 대신 `uv sync` 한 번이면 된다(Python 3.12와 `uv.lock`의 버전 그대로 설치). 설치·실행·시험·기능별 시작점은 [개발 시작 안내](docs/guides/GUIDE_개발시작_v0.1.md)에 있다.

```bash
# 1) 수집
python tools/collect_bizinfo.py                 # 기업마당 전체
python tools/collect_kstartup_full.py           # K-Startup 전체 + 최근 1년

# 2) 정리 · 정규화
python tools/preprocess_notices.py              # 정리층  → data/cleaned/<날짜>/
python tools/normalize_values.py                # 값 정규화 → data/normalized/<날짜>/

# 3) 분석 · 그래프
python tools/eda_domain.py                      # EDA 집계와 그림
python tools/graphrag/build.py export           # Neo4j 적재용 노드 · 관계 파일
python tools/graphrag/build.py compare          # 그래프 평가기 vs SQL 비교

# 4) API 서버
uvicorn api.main:app --reload                   # http://localhost:8000/docs
```

> [!WARNING]
> API 키와 `.env`는 저장소에 올리지 않습니다(`.gitignore`). 공유 Neo4j Aura에는 함부로 쓰지 말고, 실험은 로컬 Neo4j에서 합니다.

## 📚 문서

| 구분 | 문서 |
| --- | --- |
| **전체 목차** | [문서 목차](docs/README.md) · [측정 요약](docs/evaluation/summary/README.md) · [설계 결정 기록(ADR)](docs/adr/README.md) · [API 명세](docs/api/HTTP_API.md) · [채팅 이벤트 명세](docs/api/CHAT_EVENTS.md) |
| 기획 | [기획 보고서](docs/plan/%5B기획설계%5D%20MLE_기획보고서_2팀.md) · [기초 설계서](docs/plan/MLE_2팀_기초%20설계.md) · [KPI 초안](docs/plan/KPI_DRAFT.md) |
| 기획 · 화면 | [화면설계서 v3.5](docs/design/MLE_2팀_화면설계서_v3.5_와이어프레임.pdf) · [화면설계서 v3 핵심화면](docs/design/화면설계서_v3_핵심화면/) · [API 명세서 v0.2](docs/design/API_명세서_v0.2.md) · [WBS](docs/design/MLE_2팀_WBS.xlsx) |
| 온톨로지 | [도메인 온톨로지 설계서](docs/ontology/%5B도메인온톨로지%5D%20MLE_도메인_온톨로지_설계서_2팀.md) · [온톨로지 필요성](docs/plan/ONTOLOGY_NECESSITY.md) · [제출 파일](docs/submission/ontology/) |
| 제출 보고서 | [docs/submission/](docs/submission/) 에 종류별로 있음. 같은 문서가 여럿이면 판 번호가 가장 큰 것이 최신 |
| 데이터 | [기업마당 명세서](docs/data/DATA_SPEC_기업마당_v0.1.md) · [EDA · 용어 표준화](docs/data/DOMAIN_ANALYSIS_EDA_용어표준화_v0.1.md) · [정리층](docs/data/PREPROCESS_정리층_설계와_결과_v0.1.md) · [값 정규화](docs/data/NORMALIZE_값정규화층과_첨부_읽기_v0.1.md) · [공통 스키마 v1](docs/data/SUPPORT_DATA_NORMALIZATION_V1.md) |
| 그래프 · 평가 | [Neo4j 적재 기록](docs/data/LOAD_Neo4j_적재기록_v0.1.md) · [SQL 대 그래프 비교 결과](docs/ontology/BASELINE_SQL_그래프_비교측정결과_v0.1.md) · [베이스라인 측정 방법](docs/evaluation/BASELINE_SQL_벡터RAG_측정방법_KPI산정근거_v0.1.md) |
| 조건 추출 | [조건 스키마 v1](docs/condition/CONDITION_SCHEMA_V1.md) · [조건 평가기 v1](docs/condition/CONDITION_EVALUATION_PROGRAM_V1.md) · [작업 기록](docs/condition/WORKLOG_20261125_CONDITION_PIPELINE.md) |
| 개발 | [개발 시작 안내](docs/guides/GUIDE_개발시작_v0.1.md) · [API 뼈대 안내](api/README.md) · [kordoc 설치](docs/guides/GUIDE_kordoc_설치_v0.1.md) |
| 정답셋 | [라벨링 가이드](docs/guides/GOLDSET_라벨링_가이드_v0.1.md) · [수기 정규화 작업 안내](docs/guides/PILOT_수기정규화_작업안내_v0.1.md) · [첨부 공고문 추출 가이드](docs/data/GUIDE_첨부_공고문_추출_가이드_v0.1.md) |

## 🗺️ 저장소 구조

```
data/
  bizinfo/ · kstartup/        # 포털별 원본 수집본
  cleaned/ · normalized/      # 정리층 · 값 정규화층
  사전/                        # 지역 코드표 · 별칭 · 묶음 사전
  지원사업_법령/                # 판정용 법령 조문 · 별표
  goldset/                    # 정답셋 후보 · 파일럿
  g2b_monthly/                # 나라장터 용역 공고(월별)
api/                          # FastAPI 서버 (routers · schemas · services)
agent/                        # 에이전트 · 검색(rag) · 가드 · 모델 연결(llm)
web/                          # Next.js 화면
config/                       # 모델 · 자동 판정 설정
deploy/ · infra/              # 배포 · 수집 크론 · 알림 · Terraform
supabase/                     # DB 마이그레이션
docs/                         # 기획 · 설계 · 데이터 · 평가 문서, design/ · diagrams/ · figures/ · submission/
tests/                        # API · 조건 스키마 · 정규화 시험
tools/
  collect_* · preprocess_* · normalize_*   # 수집 · 정리 · 정규화
  graphrag/                   # 조건 생성 · 지역 계층 · 평가기 · 검색 · SQL 비교
  *condition*                 # 조건 추출 · 논리 구조 · 정답 검수 파이프라인
  sync_graph_neo4j.py         # Neo4j 적재·동기화 (저장소 빌드와 비교, 기본 읽기 전용)
  labeler/                    # 파일럿 수기 정규화 도우미 (브라우저 HTML)
  test_*.py                   # 단위 시험
```

## 👥 누가 무엇을 했나

| 이름 | 맡은 일 | 대표 작업(병합된 PR) |
| --- | --- | --- |
| **오현탁 (팀장)** | 데이터 파이프라인 · 검색 · 모델 학습 · 배포와 운영 | 기업마당 · K-Startup 수집부터 그래프 적재까지 자동 파이프라인 [#2](https://github.com/encore-ai-campus/mle-01-final-team2/pull/2) · [#124](https://github.com/encore-ai-campus/mle-01-final-team2/pull/124) · [#355](https://github.com/encore-ai-campus/mle-01-final-team2/pull/355) · [#530](https://github.com/encore-ai-campus/mle-01-final-team2/pull/530)<br/>GraphRAG 평가기 첫 구현, 에이전트와 하이브리드 검색 [#61](https://github.com/encore-ai-campus/mle-01-final-team2/pull/61) · [#266](https://github.com/encore-ai-campus/mle-01-final-team2/pull/266) · [#353](https://github.com/encore-ai-campus/mle-01-final-team2/pull/353)<br/>조건 추출 9B QLoRA와 검색 임베딩 파인튜닝, 운영 전환 [#108](https://github.com/encore-ai-campus/mle-01-final-team2/pull/108) · [#263](https://github.com/encore-ai-campus/mle-01-final-team2/pull/263) · [#284](https://github.com/encore-ai-campus/mle-01-final-team2/pull/284) · [#340](https://github.com/encore-ai-campus/mle-01-final-team2/pull/340)<br/>AWS · Vercel 자동 배포, 모니터링, 장애 대응과 백업 [#113](https://github.com/encore-ai-campus/mle-01-final-team2/pull/113) · [#123](https://github.com/encore-ai-campus/mle-01-final-team2/pull/123) · [#473](https://github.com/encore-ai-campus/mle-01-final-team2/pull/473) · [#477](https://github.com/encore-ai-campus/mle-01-final-team2/pull/477)<br/>평가 회귀 게이트, 공고 단위 자동 처리 [#84](https://github.com/encore-ai-campus/mle-01-final-team2/pull/84) · [#512](https://github.com/encore-ai-campus/mle-01-final-team2/pull/512) |
| **송진명** | 판정 규칙 · 공고 질의 · 가드레일 · 화면 | 상위 법령 데이터, 기관 이름 정규화 [#5](https://github.com/encore-ai-campus/mle-01-final-team2/pull/5) · [#177](https://github.com/encore-ai-campus/mle-01-final-team2/pull/177)<br/>공고 질의(CRAG v2)와 그래프 근거 답변 [#125](https://github.com/encore-ai-campus/mle-01-final-team2/pull/125) · [#332](https://github.com/encore-ai-campus/mle-01-final-team2/pull/332)<br/>새 공고 네 구분 자동 판정, 중소벤처24 수집 [#522](https://github.com/encore-ai-campus/mle-01-final-team2/pull/522) · [#491](https://github.com/encore-ai-campus/mle-01-final-team2/pull/491)<br/>가드레일 보강, RAGAS 데이터셋과 장애 골든셋 [#466](https://github.com/encore-ai-campus/mle-01-final-team2/pull/466) · [#496](https://github.com/encore-ai-campus/mle-01-final-team2/pull/496) · [#507](https://github.com/encore-ai-campus/mle-01-final-team2/pull/507)<br/>신청서 초안, 관심 공고, 챗봇 '각이'와 화면 디자인 [#285](https://github.com/encore-ai-campus/mle-01-final-team2/pull/285) · [#333](https://github.com/encore-ai-campus/mle-01-final-team2/pull/333) · [#372](https://github.com/encore-ai-campus/mle-01-final-team2/pull/372) |
| **백관민** | 조건 추출 · 정답셋 · 자격 판정 엔진 평가 | 공통 공고 스키마, 나라장터 공고 정규화 [#9](https://github.com/encore-ai-campus/mle-01-final-team2/pull/9) · [#39](https://github.com/encore-ai-campus/mle-01-final-team2/pull/39)<br/>조건 추출 파이프라인과 추출 실패 진단 [#44](https://github.com/encore-ai-campus/mle-01-final-team2/pull/44) · [#335](https://github.com/encore-ai-campus/mle-01-final-team2/pull/335)<br/>조건 정답셋 검수와 고정 평가 자료 [#38](https://github.com/encore-ai-campus/mle-01-final-team2/pull/38) · [#271](https://github.com/encore-ai-campus/mle-01-final-team2/pull/271) · [#403](https://github.com/encore-ai-campus/mle-01-final-team2/pull/403)<br/>자격 판정 엔진 개선, 공식 원문 검증 [#287](https://github.com/encore-ai-campus/mle-01-final-team2/pull/287) · [#395](https://github.com/encore-ai-campus/mle-01-final-team2/pull/395) · [#422](https://github.com/encore-ai-campus/mle-01-final-team2/pull/422)<br/>멀티 에이전트와 GraphRAG 통합 개선 [#323](https://github.com/encore-ai-campus/mle-01-final-team2/pull/323) · [#484](https://github.com/encore-ai-campus/mle-01-final-team2/pull/484) |

병합된 PR을 바탕으로 정리한 대표 작업이며, 서로의 영역을 함께 고친 PR도 많습니다. 사람별 커밋은 `git shortlog -sn --no-merges`로 볼 수 있습니다.

## 📅 일정

| 기간 | 단계 |
| --- | --- |
| 11.17 ~ 11.20 | 기획 |
| 11.23 ~ 11.27 | 데이터 수집 · 정리, 도메인 온톨로지 설계 |
| 3 ~ 4주차 | 요건 추출 · 적재, PoC · 중간 발표 |
| 5 ~ 6주차 | 검색 · 추론 엔진, 서비스 화면 |
| 7 ~ 8주차 | 평가 · 배포 |
| 2027.01.08 | 최종 발표 |

## ⚖️ 데이터 출처와 고지

- 기업마당 지원사업정보 API, K-Startup 조회 서비스(공공데이터포털), 법제처 국가법령정보 OPEN API, 행정안전부 법정동코드.
- K-Startup 공고 페이지와 첨부는 robots.txt가 수집을 금지해 받지 않습니다. 기업마당 첨부 원본은 로컬에만 두고 저장소에 올리지 않습니다.
- 판정 결과는 참고용입니다. 법적 · 세무 자문이나 선정 가능성 예측을 하지 않습니다.

## 📄 라이선스

- 코드와 팀이 직접 쓴 문서는 [Apache License 2.0](LICENSE)을 따릅니다.
- `data/` 폴더와, 다른 폴더에 실린 공고문 · 법령 · 공공 API 원문은 **제외**합니다. 이 자료는 제공 기관의 이용 조건을 따릅니다.
- 공고 첨부와 법령 PDF를 읽는 수집 도구는 PyMuPDF(AGPL-3.0 또는 상용 라이선스)를 씁니다. 서버 이미지에도 설치되지만 사용자 요청을 처리할 때는 쓰지 않습니다. 이 코드를 배포하거나 서비스에 쓰려면 PyMuPDF의 조건을 따로 확인해야 합니다.

<div align="center">
<sub>근거it · 엔코아 AI 캠퍼스 MLE 1기 2팀</sub>
</div>
