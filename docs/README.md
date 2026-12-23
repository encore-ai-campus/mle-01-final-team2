# 문서 목차

찾는 것에 따라 폴더가 나뉜다.

```text
docs/
├─ 지금 어떻게 동작하나
│  ├─ api/            HTTP API와 채팅 이벤트 명세 (자동 생성)
│  ├─ architecture/   기능 설계와 규칙
│  ├─ ontology/       그래프 구조와 온톨로지
│  ├─ data/           수집, 정리, 적재
│  ├─ condition/      조건 추출, 정답, 평가기
│  └─ cards/          모델 카드와 데이터 카드
├─ 왜 그렇게 정했나
│  ├─ adr/            되돌리기 비싼 결정, 날짜별 결정 목록
│  ├─ plan/           처음 설계와 계획
│  └─ meetings/       회의 결정표와 멘토링 기록
├─ 무엇을 재 봤나
│  ├─ evaluation/     측정, 실험, 비교 보고서
│  └─ reviews/        점검과 날짜별 검증 기록
├─ 어떻게 하나
│  └─ guides/         안내, 절차, 점검표
└─ 그 밖
   ├─ design/         화면설계서와 구현 전 API 초안
   ├─ portfolio/      포트폴리오와 비슷한 서비스 비교
   ├─ submission/     제출물
   ├─ figures/ · images/ · diagrams/ · development/
   └─ old/            지난 판
```

문서 경로가 바뀌어 안 열리면 [옛 경로 대조표](MOVED.md)를 본다.

## 지금 어떻게 동작하나

| 알고 싶은 것 | 문서 |
|---|---|
| 전체 구조와 실행 방법 | [저장소 README](../README.md), [API 안내](../api/README.md) |
| HTTP API 목록과 형식 | [HTTP_API](api/HTTP_API.md), [openapi.json](api/openapi.json) (코드에서 자동 생성) |
| 채팅 이벤트, 에이전트 사이 데이터 | [CHAT_EVENTS](api/CHAT_EVENTS.md) (코드에서 자동 생성) |
| 그래프 구조 | [Neo4j 스키마](ontology/SCHEMA_Neo4j_그래프스키마정의서_v0.1.md), [온톨로지 설계서](ontology/%5B도메인온톨로지%5D%20MLE_도메인_온톨로지_설계서_2팀.md) |
| 검색에 그래프를 쓰는 방법 | [그래프 신호 설계](architecture/DESIGN_그래프신호_RAG_GRAPH_BOOST_v0.1.md) |
| 요건 검수 | [검수 큐](architecture/DESIGN_요건검수큐_v0.1.md), [자동 검수](architecture/DESIGN_자동검수_20261218.md) |
| 데이터 정리와 정규화 | [정리층](data/PREPROCESS_정리층_설계와_결과_v0.1.md), [값 정규화](data/NORMALIZE_값정규화층과_첨부_읽기_v0.1.md) |
| 조건 스키마와 평가기 | [조건 스키마](condition/CONDITION_SCHEMA_V1.md), [조건 평가기](condition/CONDITION_EVALUATION_PROGRAM_V1.md) |
| 학습한 모델과 데이터 | [9B 모델 카드](cards/MODEL_CARD_qwen35_9b_v3_r16.md), [임베딩 모델 카드](cards/MODEL_CARD_embeddinggemma2_ft_nat.md), [학습 데이터 카드](cards/DATA_CARD_sft_conditions_v2.md) |

## 왜 그렇게 정했나

| 알고 싶은 것 | 문서 |
|---|---|
| 되돌리기 비싼 결정 | [ADR](adr/README.md) |
| 날짜별 작은 결정 | [사용자 결정 목록](adr/DECISIONS_사용자결정_팀검토전_v0.1.md) |
| 처음 설계와 기획 | [기초 설계서](plan/MLE_2팀_기초%20설계.md), [기획 보고서](plan/%5B기획설계%5D%20MLE_기획보고서_2팀.md) (2026-11 기준, 지금 구현과 다른 곳이 있다) |

## 무엇을 재 봤나

| 알고 싶은 것 | 문서 |
|---|---|
| 모델별 정확도·시간·오류율 | [모델 비교](evaluation/EVAL_모델별_정확도_응답시간_오류율_비교_20261216.md), [모델 × 검색 방식](evaluation/EVAL_통합비교_모델x검색방식_20261216.md) |
| 공고 질의 답변 | [공고 지목 평가](evaluation/EVAL_공고지목_근거기준_20261215.md), [야간 측정 2](evaluation/EVAL_야간측정2_9B_20261218.md) |
| 검색 | [RRF 전후 비교](evaluation/EVAL_RRF_전후_검색비교_20261216.md), [임베딩 비교](evaluation/ADR_001_임베딩모델_v0.8.md) |
| 그래프의 효과 | [GraphRAG 평가](evaluation/EVAL_그래프근거_GraphRAG_20261214.md), [SQL과 그래프 비교](ontology/BASELINE_SQL_그래프_비교측정결과_v0.1.md) |
| 조건 추출과 파인튜닝 | [실험 종합](evaluation/EXPERIMENT_모델_학습_평가_종합_20261211.md), [검수 초안 비교](evaluation/EVAL_검수초안_9B_vs_luna_20261222.md) |
| 가드레일 | [점검표](guides/CHECKLIST_가드레일_v1.md), [가드 재학습 비교](plan/PLAN_가드9B_재학습_v0.1.md) |
| 장애 전환 | [모델 장애 전환](evaluation/EVAL_LLM장애전환_20261222.md), [예외 처리·장애 복구 점검](reviews/REVIEW_예외처리_장애복구_점검_20261222.md) |

## 어떻게 하나

| 하려는 일 | 문서 |
|---|---|
| 개발 환경 만들기 | [개발 시작](guides/GUIDE_개발시작_v0.1.md), [도구 사용](guides/GUIDE_도구_사용안내_v0.1.md) |
| 배포와 데이터 수집 | [배포 점검](guides/GUIDE_배포점검_v0.1.md) |
| 장애가 났을 때 | [장애 복구와 플랜 B](guides/RUNBOOK_장애복구_플랜B_v0.1.md) |
| 모니터링 | [모니터링](guides/GUIDE_모니터링_v0.1.md) |
| 학습과 모델 교체 | [QLoRA 학습](guides/GUIDE_Qwen_QLoRA_학습_v0.1.md), [임베딩 운영 전환](guides/RUNBOOK_임베딩운영전환_v0.2.md) |
| 라벨링 | [라벨링 안내](guides/GOLDSET_라벨링_가이드_v0.1.md) |

## 새 문서를 쓸 때

- `docs/` 바로 아래에는 두지 않는다. 위 폴더 중 하나에 넣는다.
- 되돌리기 비싼 결정은 `adr/`에 한 장으로 쓴다.
- 측정은 `evaluation/EVAL_주제_날짜.md`, 절차는 `guides/GUIDE_` 또는 `guides/RUNBOOK_`으로 시작한다.
- `api/`는 손으로 고치지 않는다. `python tools/export_contracts.py`로 만든다.
- 자주 찾을 문서만 이 목차에 한 줄 더한다.
