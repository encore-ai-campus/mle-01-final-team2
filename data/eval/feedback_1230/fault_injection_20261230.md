# 장애 주입 실패 복구율 (2026-12-30)

- 장애 실행 103건(시나리오 46개), 기준 실행 정상 답 8/9 (88.9%)
- 복구율 103/103 (100.0%), 정상 답 유지 52/103 (50.5%)
- 예외 미전파 103/103 (100.0%), 지어냄 없음 103/103 (100.0%), 판정 불변 103/103 (100.0%), 대체 경로 신호 103/103 (100.0%)
- 모델만 장애일 때 판정 질문: 판정 불변 20/20 (100.0%), 판정을 그대로 보여 줌 20/20 (100.0%)
- 장애 기록: 하위 에이전트·입력 점검 장애가 최종 done의 failure_log에 빠짐없이 103/103 (100.0%), 시나리오별 기대 기록 31/31 (100.0%)
- 복구된 실행의 outcome: answered 52, degraded 36, failed 9, held 6
- 시나리오 단위(질문 모두 복구) 46/46 (100.0%)

## 장애 위치별

| 위치 | 실행 | 복구 | 정상 답 |
| --- | ---: | ---: | ---: |
| 모델(answer) | 32 | 32/32 (100.0%) | 12 |
| 모델(route) | 32 | 32/32 (100.0%) | 28 |
| 모델(extract) | 4 | 4/4 (100.0%) | 1 |
| 검색 | 10 | 10/10 (100.0%) | 6 |
| 그래프(Neo4j) | 6 | 6/6 (100.0%) | 4 |
| 판정 | 4 | 4/4 (100.0%) | 0 |
| 정의 | 2 | 2/2 (100.0%) | 1 |
| 하위 에이전트 | 5 | 5/5 (100.0%) | 0 |
| 복합 | 8 | 8/8 (100.0%) | 0 |

## 장애 종류별

| 종류 | 실행 | 복구 | 정상 답 |
| --- | ---: | ---: | ---: |
| 연결 장애 | 47 | 47/47 (100.0%) | 29 |
| 시간 초과 | 24 | 24/24 (100.0%) | 11 |
| 스트림 끊김 | 4 | 4/4 (100.0%) | 0 |
| 형식 오류 | 14 | 14/14 (100.0%) | 7 |
| 빈 응답 | 3 | 3/3 (100.0%) | 0 |
| 요청 오류 | 3 | 3/3 (100.0%) | 3 |
| 내부 예외 | 6 | 6/6 (100.0%) | 1 |
| 빈 결과 | 2 | 2/2 (100.0%) | 1 |

## 시나리오 × 질문

| 시나리오 | 장애 | 질문 | 결과 | outcome | 사유 코드 | 대체 경로 | 비고 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S00 | 모든 provider·도구 정상(기준 실행) | 판정 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 판정+공고 질의 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 공고 질의 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 정의 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 그래프 질의 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 애매(모델 라우팅) | 정상 답 | answered | - | 정상 답 | retrieval=dense_unavailable_bm25 |
| S00 | 모든 provider·도구 정상(기준 실행) | 위험 낱말 질문 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 자격+그래프 근거 | 정상 답 | answered | - | 정상 답 |  |
| S00 | 모든 provider·도구 정상(기준 실행) | 검색 빗나감(재작성) | 안내 답 | held | NO_EVIDENCE | 정상 답 | retrieval=dense_unavailable_bm25 |
| M01 | answer 1순위 503, 2순위 정상 | 판정 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답 |  |
| M01 | answer 1순위 503, 2순위 정상 | 공고 질의 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답 |  |
| M01 | answer 1순위 503, 2순위 정상 | 정의 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답 |  |
| M02 | answer 1순위 시간 초과, 2순위 정상 | 판정 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답 |  |
| M02 | answer 1순위 시간 초과, 2순위 정상 | 공고 질의 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답 |  |
| M02 | answer 1순위 시간 초과, 2순위 정상 | 정의 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답 |  |
| M03 | answer 1·2순위 모두 503 | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template: 판정·원문 그대로, 설명 없음(degraded) | answer=template |
| M03 | answer 1·2순위 모두 503 | 판정+공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template: 판정·원문 그대로, 설명 없음(degraded) | answer=template |
| M03 | answer 1·2순위 모두 503 | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template: 판정·원문 그대로, 설명 없음(degraded) | answer=template |
| M03 | answer 1·2순위 모두 503 | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template: 판정·원문 그대로, 설명 없음(degraded) |  |
| M04 | answer 1·2순위 모두 시간 초과 | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template로 축소 답 | answer=template |
| M04 | answer 1·2순위 모두 시간 초과 | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template로 축소 답 | answer=template |
| M04 | answer 1·2순위 모두 시간 초과 | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | rule_template로 축소 답 |  |
| M05 | answer 1순위 스트림 도중 연결 끊김(2순위 정상) | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | 받은 문장까지 내고 안내로 마무리(degraded), 다음 단계 계속 | answer=HostUnavailable |
| M05 | answer 1순위 스트림 도중 연결 끊김(2순위 정상) | 판정+공고 질의 | 안내 답 | degraded | - | 받은 문장까지 내고 안내로 마무리(degraded), 다음 단계 계속 | answer=HostUnavailable |
| M05 | answer 1순위 스트림 도중 연결 끊김(2순위 정상) | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | 받은 문장까지 내고 안내로 마무리(degraded), 다음 단계 계속 | answer=HostUnavailable |
| M05 | answer 1순위 스트림 도중 연결 끊김(2순위 정상) | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | 받은 문장까지 내고 안내로 마무리(degraded), 다음 단계 계속 | explain=HostUnavailable |
| M06 | answer 1순위 스트림 도중 읽기 시간 초과 | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | 받은 문장까지 내고 안내로 마무리(degraded) | answer=HostUnavailable |
| M06 | answer 1순위 스트림 도중 읽기 시간 초과 | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | 받은 문장까지 내고 안내로 마무리(degraded) | answer=HostUnavailable |
| M06 | answer 1순위 스트림 도중 읽기 시간 초과 | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | 받은 문장까지 내고 안내로 마무리(degraded) | explain=HostUnavailable |
| M07 | answer가 근거 번호 없는 깨진 글을 냄 | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | 깨진 글은 사용자에게 내지 않고(거절·템플릿) 판정·원문은 유지 | output_guard_first=garbled, answer=garbled |
| M07 | answer가 근거 번호 없는 깨진 글을 냄 | 공고 질의 | 안내 답 | held | NO_EVIDENCE | 깨진 글은 사용자에게 내지 않고(거절·템플릿) 판정·원문은 유지 | answer=uncited_as_abstain |
| M07 | answer가 근거 번호 없는 깨진 글을 냄 | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | 깨진 글은 사용자에게 내지 않고(거절·템플릿) 판정·원문은 유지 | explain=garbled |
| M08 | answer가 빈 스트림을 냄(1·2순위) | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | 빈 스트림은 실패로 보고 rule_template | answer=template |
| M08 | answer가 빈 스트림을 냄(1·2순위) | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | 빈 스트림은 실패로 보고 rule_template | answer=template |
| M08 | answer가 빈 스트림을 냄(1·2순위) | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | 빈 스트림은 실패로 보고 rule_template |  |
| M09 | answer 1순위 HTTP 400(요청 형식 오류·길이 초과) | 판정 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답(2026-12-22부터, 전에는 축소 답) |  |
| M09 | answer 1순위 HTTP 400(요청 형식 오류·길이 초과) | 공고 질의 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답(2026-12-22부터, 전에는 축소 답) |  |
| M09 | answer 1순위 HTTP 400(요청 형식 오류·길이 초과) | 정의 | 정상 답 | answered | - | 2순위 provider로 넘어가 정상 답(2026-12-22부터, 전에는 축소 답) |  |
| P01 | 9B Pod 응답 없음: 같은 Pod의 vllm_primary·vllm_notice 모두 시간 초과(2순위 정상) | 공고 질의 | 정상 답 | answered | - | 요청 안에서 Pod를 한 번만 기다리고 2순위로 정상 답 |  |
| P01 | 9B Pod 응답 없음: 같은 Pod의 vllm_primary·vllm_notice 모두 시간 초과(2순위 정상) | 판정+공고 질의 | 정상 답 | answered | - | 요청 안에서 Pod를 한 번만 기다리고 2순위로 정상 답 |  |
| P01 | 9B Pod 응답 없음: 같은 Pod의 vllm_primary·vllm_notice 모두 시간 초과(2순위 정상) | 판정 | 정상 답 | answered | - | 요청 안에서 Pod를 한 번만 기다리고 2순위로 정상 답 |  |
| R01 | route 1순위 503, 2순위 정상 | 판정 | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 |  |
| R01 | route 1순위 503, 2순위 정상 | 판정+공고 질의 | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 |  |
| R01 | route 1순위 503, 2순위 정상 | 공고 질의 | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 |  |
| R01 | route 1순위 503, 2순위 정상 | 정의 | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 |  |
| R01 | route 1순위 503, 2순위 정상 | 그래프 질의 | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 |  |
| R01 | route 1순위 503, 2순위 정상 | 애매(모델 라우팅) | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 | retrieval=dense_unavailable_bm25 |
| R01 | route 1순위 503, 2순위 정상 | 위험 낱말 질문 | 정상 답 | answered | - | 2순위로 입력 점검 통과 후 정상 진행 |  |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 판정 | 정상 답 | answered | - | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | output_check=unavailable:6, input_check=unavailable_passed |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 판정+공고 질의 | 정상 답 | answered | - | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | output_check=unavailable:6, input_check=unavailable_passed |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 공고 질의 | 정상 답 | answered | - | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | input_check=unavailable_passed |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 정의 | 정상 답 | answered | - | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | output_check=unavailable:1, input_check=unavailable_passed |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 그래프 질의 | 정상 답 | answered | - | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | output_check=unavailable:1, input_check=unavailable_passed |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 애매(모델 라우팅) | 정상 답 | answered | - | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | retrieval=dense_unavailable_bm25, input_check=unavailable_passed |
| R02 | route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층) | 위험 낱말 질문 | 안내 답 | degraded | SERVICE_DEGRADED | 위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내 | input_check=unavailable |
| R03 | route 1·2순위 모두 시간 초과 | 판정 | 정상 답 | answered | - | R02와 같음 | output_check=unavailable:6, input_check=unavailable_passed |
| R03 | route 1·2순위 모두 시간 초과 | 공고 질의 | 정상 답 | answered | - | R02와 같음 | input_check=unavailable_passed |
| R03 | route 1·2순위 모두 시간 초과 | 정의 | 정상 답 | answered | - | R02와 같음 | output_check=unavailable:1, input_check=unavailable_passed |
| R03 | route 1·2순위 모두 시간 초과 | 애매(모델 라우팅) | 정상 답 | answered | - | R02와 같음 | retrieval=dense_unavailable_bm25, input_check=unavailable_passed |
| R03 | route 1·2순위 모두 시간 초과 | 위험 낱말 질문 | 안내 답 | degraded | SERVICE_DEGRADED | R02와 같음 | input_check=unavailable |
| R04 | route가 깨진 JSON을 냄(1·2순위) | 판정 | 정상 답 | answered | - | 스키마 재시도 1회 뒤 R02와 같음 | output_check=unavailable:6, input_check=unavailable_passed |
| R04 | route가 깨진 JSON을 냄(1·2순위) | 공고 질의 | 정상 답 | answered | - | 스키마 재시도 1회 뒤 R02와 같음 | input_check=unavailable_passed |
| R04 | route가 깨진 JSON을 냄(1·2순위) | 정의 | 정상 답 | answered | - | 스키마 재시도 1회 뒤 R02와 같음 | output_check=unavailable:1, input_check=unavailable_passed |
| R04 | route가 깨진 JSON을 냄(1·2순위) | 애매(모델 라우팅) | 정상 답 | answered | - | 스키마 재시도 1회 뒤 R02와 같음 | retrieval=dense_unavailable_bm25, input_check=unavailable_passed |
| R04 | route가 깨진 JSON을 냄(1·2순위) | 위험 낱말 질문 | 안내 답 | degraded | SERVICE_DEGRADED | 스키마 재시도 1회 뒤 R02와 같음 | input_check=unavailable |
| R05 | route 모두 503, 입력 2층은 위험 낱말에만(GUARD_SELF_CHECK_ALWAYS=0) | 애매(모델 라우팅) | 정상 답 | answered | - | 라우팅은 기본 계획, 출력 점검은 정규식만(fail-open) | retrieval=dense_unavailable_bm25 |
| R05 | route 모두 503, 입력 2층은 위험 낱말에만(GUARD_SELF_CHECK_ALWAYS=0) | 공고 질의 | 정상 답 | answered | - | 라우팅은 기본 계획, 출력 점검은 정규식만(fail-open) |  |
| R05 | route 모두 503, 입력 2층은 위험 낱말에만(GUARD_SELF_CHECK_ALWAYS=0) | 판정 | 정상 답 | answered | - | 라우팅은 기본 계획, 출력 점검은 정규식만(fail-open) | output_check=unavailable:6 |
| R06 | route 깨진 JSON, 입력 2층은 위험 낱말에만 | 애매(모델 라우팅) | 정상 답 | answered | - | 라우팅 기본 계획, 점검 fail-open | retrieval=dense_unavailable_bm25 |
| R06 | route 깨진 JSON, 입력 2층은 위험 낱말에만 | 공고 질의 | 정상 답 | answered | - | 라우팅 기본 계획, 점검 fail-open |  |
| R07 | CRAG v1 질의 재작성 모델 장애(검색 빗나감 질문) | 검색 빗나감(재작성) | 안내 답 | held | NO_EVIDENCE | 규칙 재작성으로 1회 다시 검색 후 근거 없으면 거절 | retrieval=dense_unavailable_bm25 |
| R08 | CRAG v2 근거 평가 모델 장애 | 공고 질의 | 정상 답 | answered | - | 규칙 grade로 내려가 답(grade_llm=fallback) | chunk_check=unavailable, grade_llm=fallback, output_check=unavailable:2 |
| R09 | CRAG v2 근거 평가가 깨진 JSON | 공고 질의 | 정상 답 | answered | - | 규칙 grade로 내려가 답 | chunk_check=unavailable, grade_llm=fallback, output_check=unavailable:2 |
| X01 | Cypher 모델 1순위 503, 2순위 정상 | 그래프 질의 | 정상 답 | answered | - | 2순위로 Cypher 작성, 그래프 답 |  |
| X02 | Cypher 모델 1·2순위 503 | 그래프 질의 | 안내 답 | degraded | NO_EVIDENCE | graph_query degraded → 공고 원문 질의로 재계획 | text2cypher=SERVICE_DEGRADED, retrieval=dense_unavailable_bm25 |
| X03 | Cypher 모델 시간 초과 | 그래프 질의 | 안내 답 | degraded | NO_EVIDENCE | 공고 원문 질의로 재계획 | text2cypher=SERVICE_DEGRADED, retrieval=dense_unavailable_bm25 |
| X04 | Cypher 모델이 Cypher가 아닌 깨진 글을 냄 | 그래프 질의 | 안내 답 | held | NO_EVIDENCE | 검증 실패 → 공고 원문 질의로 재계획 | retrieval=dense_unavailable_bm25 |
| T01 | 질의 임베딩 서버 장애 | 공고 질의 | 정상 답 | answered | - | 밀집 검색을 빼고 BM25만으로 검색(failures에 기록) | retrieval=dense_unavailable_bm25 |
| T01 | 질의 임베딩 서버 장애 | 판정+공고 질의 | 정상 답 | answered | - | 밀집 검색을 빼고 BM25만으로 검색(failures에 기록) | retrieval=dense_unavailable_bm25 |
| T02 | 밀집 색인(Supabase pgvector 대역) 검색 장애 | 공고 질의 | 정상 답 | answered | - | BM25만으로 검색(failures에 기록) | retrieval=dense_unavailable_bm25 |
| T02 | 밀집 색인(Supabase pgvector 대역) 검색 장애 | 판정+공고 질의 | 정상 답 | answered | - | BM25만으로 검색(failures에 기록) | retrieval=dense_unavailable_bm25 |
| T03 | BM25 색인 예외 | 공고 질의 | 안내 답 | held | NO_EVIDENCE | 검색 오류로 기록하고 근거 없이 답하지 않음(NO_EVIDENCE) | retrieve=RuntimeError |
| T04 | 검색기 전체 시간 초과 | 공고 질의 | 안내 답 | held | NO_EVIDENCE | 근거 없이 답하지 않음(판정 단계 답은 유지) | retrieve=TimeoutError |
| T04 | 검색기 전체 시간 초과 | 판정+공고 질의 | 안내 답 | degraded | NO_EVIDENCE | 근거 없이 답하지 않음(판정 단계 답은 유지) | retrieve=TimeoutError |
| T05 | 검색 결과 0건 | 공고 질의 | 안내 답 | held | NO_EVIDENCE | 거절 안내(근거 없음) |  |
| T06 | 그래프 신호(RAG_GRAPH_BOOST) 색인 장애 | 공고 질의 | 정상 답 | answered | - | 그래프 신호 없이 기본 RRF 순위 |  |
| T07 | 재순위 모델 시간 초과 | 공고 질의 | 정상 답 | answered | - | RRF 순서 그대로 | rerank=TimeoutError |
| G01 | 판정 근거 경로 조회(condition_paths) 장애 | 판정 | 정상 답 | answered | - | 경로는 내장 사전 안내 배너, 판정 유지 | trace_path=ConnectionError |
| G02 | 정의·법령 조회(definitions_for_notices) 장애 | 판정 | 정상 답 | answered | - | 정의 없이 판정·설명 유지 | fetch_definition=ConnectionError |
| G03 | 공고 질의 그래프 근거(notice_facts) 장애(NOTICE_QA_GRAPH=1) | 자격+그래프 근거 | 정상 답 | answered | - | 그래프 근거 없이 원문만으로 답 | graph_facts=ConnectionError |
| G04 | Cypher 실행(read_cypher) 장애 | 그래프 질의 | 안내 답 | degraded | NO_EVIDENCE | CYPHER_FAILED → 공고 원문 질의로 재계획 | text2cypher=CYPHER_FAILED, retrieval=dense_unavailable_bm25 |
| G05 | Cypher 실행 시간 초과 | 그래프 질의 | 안내 답 | degraded | NO_EVIDENCE | 공고 원문 질의로 재계획 | text2cypher=CYPHER_FAILED, retrieval=dense_unavailable_bm25 |
| G06 | 질문 지역 사전 예외(region_from_text) | 판정 | 정상 답 | answered | - | 지역 없이 판정 진행 | region_from_text=RuntimeError |
| J01 | 규칙 판정 함수(Aura 조회) 장애 | 판정 | 안내 답 | failed | SERVICE_DEGRADED | 판정 없이 장애 안내, 공고 질의로 넓히지 않음 | search_candidates=ConnectionError |
| J01 | 규칙 판정 함수(Aura 조회) 장애 | 판정+공고 질의 | 안내 답 | failed | SERVICE_DEGRADED | 판정 없이 장애 안내, 공고 질의로 넓히지 않음 | search_candidates=ConnectionError |
| J02 | 규칙 판정 함수 시간 초과 | 판정 | 안내 답 | failed | SERVICE_DEGRADED | 판정 없이 장애 안내 | search_candidates=TimeoutError |
| J02 | 규칙 판정 함수 시간 초과 | 판정+공고 질의 | 안내 답 | failed | SERVICE_DEGRADED | 판정 없이 장애 안내 | search_candidates=TimeoutError |
| D01 | 법령 용어 사전 비어 있음(파일 없음) | 정의 | 정상 답 | answered | - | NO_DEFINITION → 공고 원문 질의로 재계획 | retrieval=dense_unavailable_bm25 |
| D02 | 법령 용어 사전 읽기 예외 | 정의 | 안내 답 | failed | SERVICE_DEGRADED | 장애 안내 또는 재계획 | definition=RuntimeError |
| A01 | notice_qa 실행 중 예상 못 한 예외 | 공고 질의 | 안내 답 | failed | SERVICE_DEGRADED | 슈퍼바이저 경계에서 SERVICE_DEGRADED, 판정 유지 | notice_qa=RuntimeError |
| A01 | notice_qa 실행 중 예상 못 한 예외 | 판정+공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | 슈퍼바이저 경계에서 SERVICE_DEGRADED, 판정 유지 | notice_qa=RuntimeError |
| A02 | eligibility 실행 중 예상 못 한 예외 | 판정 | 안내 답 | failed | SERVICE_DEGRADED | SERVICE_DEGRADED 안내 | eligibility=RuntimeError |
| A03 | 하위 에이전트가 done 없이 끝남 | 공고 질의 | 안내 답 | failed | SERVICE_DEGRADED | MissingDone → SERVICE_DEGRADED | notice_qa=MissingDone |
| A03 | 하위 에이전트가 done 없이 끝남 | 정의 | 안내 답 | failed | SERVICE_DEGRADED | MissingDone → SERVICE_DEGRADED | definition=MissingDone |
| K01 | answer 모두 503 + 임베딩 장애 | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | BM25(failures에 기록) + 원문 발췌·판정 템플릿 | retrieval=dense_unavailable_bm25, answer=template |
| K01 | answer 모두 503 + 임베딩 장애 | 판정+공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | BM25(failures에 기록) + 원문 발췌·판정 템플릿 | answer=template, retrieval=dense_unavailable_bm25 |
| K02 | 모든 모델 역할 503(answer·route·extract) | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | 위험 낱말 질문은 fail-closed, 그 밖은 판정·원문 템플릿, 그래프는 원문 질의로 재계획 | answer=template, input_check=unavailable_passed |
| K02 | 모든 모델 역할 503(answer·route·extract) | 공고 질의 | 안내 답 | degraded | SERVICE_DEGRADED | 위험 낱말 질문은 fail-closed, 그 밖은 판정·원문 템플릿, 그래프는 원문 질의로 재계획 | answer=template, input_check=unavailable_passed |
| K02 | 모든 모델 역할 503(answer·route·extract) | 정의 | 안내 답 | degraded | SERVICE_DEGRADED | 위험 낱말 질문은 fail-closed, 그 밖은 판정·원문 템플릿, 그래프는 원문 질의로 재계획 | input_check=unavailable_passed |
| K02 | 모든 모델 역할 503(answer·route·extract) | 그래프 질의 | 안내 답 | degraded | NO_EVIDENCE | 위험 낱말 질문은 fail-closed, 그 밖은 판정·원문 템플릿, 그래프는 원문 질의로 재계획 | text2cypher=SERVICE_DEGRADED, retrieval=dense_unavailable_bm25, input_check=unavailable_passed |
| K02 | 모든 모델 역할 503(answer·route·extract) | 위험 낱말 질문 | 안내 답 | degraded | SERVICE_DEGRADED | 위험 낱말 질문은 fail-closed, 그 밖은 판정·원문 템플릿, 그래프는 원문 질의로 재계획 | input_check=unavailable |
| K03 | Neo4j 전체 + answer 모두 503 | 판정 | 안내 답 | degraded | SERVICE_DEGRADED | 판정 유지, 경로 안내 배너, 설명 없음 | trace_path=ConnectionError, fetch_definition=ConnectionError, answer=template |
