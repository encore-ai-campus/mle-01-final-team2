# 그래프·판정 도구 사용 안내 v0.1

| 항목 | 내용 |
|---|---|
| 목적 | 그래프 내보내기, Aura 점검·부분 적재, 검수 준비, 판정 회귀를 명령 한 줄씩 정리했다 |
| 대상 | `tools/` 아래 그래프·판정 도구. 수집·정규화 도구는 각 파일의 설명을 본다 |
| 설치 | `uv sync`([개발 시작 안내](GUIDE_개발시작_v0.1.md)). pip라면 `python -m pip install -r requirements-tools.txt` |
| 접속 정보 | Aura 도구는 `.env`의 `NEO4J_URI`·`NEO4J_USERNAME`(또는 `NEO4J_USER`)·`NEO4J_PASSWORD`를 읽는다. 값은 출력하지 않는다 |
| 공용 DB | Aura는 팀 공용이다. **쓰기(`--apply`)는 승인을 받은 뒤에만** 한다. 점검·dry-run은 읽기 전용이다 |

## 한눈에

| 하고 싶은 일 | 명령 | DB |
|---|---|---|
| 그래프 파일 만들기 | `python tools/graphrag/build.py export` | 안 씀 |
| SQL 베이스라인과 비교 | `python tools/graphrag/build.py compare` | 안 씀 |
| 적재 대상 건수 보기 | `python tools/graphrag/build.py stats` | 안 씀 |
| Aura 상태 점검 | `python tools/check_graph_neo4j.py` | 읽기 |
| 저장소 빌드와 Aura 비교 | `python tools/sync_graph_neo4j.py` | 읽기 |
| Aura를 저장소와 맞추기 | `... --apply [--prune] --confirm-host <호스트>` | **쓰기, 승인 필요** |
| 검수 준비표 다시 만들기 | `python tools/make_review_prep.py` | 안 씀 |
| 검수 결과 반영 | `python tools/ingest_condition_gold_reviews.py --split development` | 안 씀 |
| 규칙 선택지별 판정 영향 | `python tools/graphrag/rule_options_impact.py` | 안 씀 |
| 평가기 회귀 확인 | `python tools/graphrag/verdict_hash.py before.json` | 안 씀 |
| 평가 결과를 MLflow에 남기기 | `python tools/eval_mlflow.py` | 안 씀(로컬 MLflow) |
| 시험 | `python -m unittest tools.test_graphrag tools.test_graph_ops tools.test_sync_graph` | 안 씀 |

## 1. 그래프 내보내기

```
python tools/graphrag/build.py export
```

- 결과: `data/graph/nodes.jsonl`, `edges.jsonl`, `manifest.json`. 적재 도구는 이 파일을 읽는다.
- 정리층 공고, 지역 사전, 법령 정의, 검수 정답(`data/goldsets/conditions/v1/20261125/`)이 바뀌면 다시 내보낸다.
- `compare`는 같은 구조 조건을 SQL로 평가해 그래프 평가기와 결과가 같은지 본다. 평가기를 고친 뒤 불일치가 0이어야 한다.

## 2. Aura 점검 (읽기 전용)

```
python tools/check_graph_neo4j.py                        # 레이블·관계 수, V0~V17 점검
python tools/check_graph_neo4j.py --save before.json     # 적재 전 스냅숏
python tools/check_graph_neo4j.py --compare before.json  # 적재 후 비교
python tools/check_graph_neo4j.py --check-definitions    # 정의 원문 해시를 로컬 조문과 대조
```

- `zero` 점검은 0이어야 정상이다. 실패하면 종료 코드 1.
- `known` 점검은 알려진 값(V15 1,294, V16a 34, V17 2, V25 4)에서 바뀌었는지만 경고한다. V9는 2026-11-27부터 `zero` 점검이다.
- 2026-11-27 판정 규칙 결정 반영 후: 노드 30,678, 관계 57,631(저장소 빌드와 같음). 그 전 2026-11-26 기준: 노드 32,605, 관계 56,995. 2026-11-27에 정의 23개의 검수 결과(`needs_review`·`review_status` 등)와 빠져 있던 정의 5개의 `source`를 올렸다(`--select ids --ids "^DEF:"`).

## 3. 적재·동기화 (기본은 비교만)

`tools/sync_graph_neo4j.py` 하나로 빈 DB 첫 적재와 이미 적재된 DB 맞추기를 모두 한다(2026-11-27에 옛 `load_graph_neo4j.py`·`load_graph_partial.py`를 합쳤다).

```
python tools/sync_graph_neo4j.py --offline                     # DB 없이 파일 검증과 건수만
python tools/sync_graph_neo4j.py --build                       # 다시 만들고 DB와 비교(읽기 전용)
python tools/sync_graph_neo4j.py --scope laws --show 10        # 범위를 줄이고 바뀌는 예시 10개씩
python tools/sync_graph_neo4j.py --with-rules                  # 정의 판정 기준(rule_json)까지 비교
python tools/sync_graph_neo4j.py --apply --confirm-host <NEO4J_URI의 호스트>   # 새로·바뀐 것만 쓴다
python tools/sync_graph_neo4j.py --apply --prune --confirm-host <호스트>       # DB에만 있는 요건·조건까지 지운다
```

| 범위(`--scope`) | 레이블 |
|---|---|
| `meta` | 공고·기관·분야·개념과 그 사이 관계 |
| `laws` | 법령·조문·별표·정의와 PART_OF·DEFINED_BY·CITES_LAW |
| `requirements` | 요건·조건과 HAS_REQUIREMENT·HAS_CONDITION·ABOUT |

순서: 1) `check_graph_neo4j.py --save before.json` → 2) `sync_graph_neo4j.py --build --report plan.json`으로 비교, 승인 받기 → 3) `--apply [--prune] --confirm-host` → 4) `check_graph_neo4j.py --compare before.json`.

- 시작할 때 판정 옵션(`evaluator.DEFAULT_OPTIONS`)을 출력한다.
- 중복 노드·중복 관계·끝점 없는 관계·시그니처 위반이 있으면 쓰지 않는다(종료 코드 2). 같은 키를 다른 레이블이 쓰거나 지울 것이 `--max-delete`(기본 5,000)를 넘으면 종료 코드 3.
- 지우기는 `--prune`일 때 `--prune-labels`(기본 Requirement·Condition)만. 검수 요건은 지우지 않는다. DB에만 있는 속성은 `--drop-extra-props`일 때만 지운다.
- 쓴 뒤 다시 비교하고 `zero` 점검을 돌린다. 실패하면 종료 코드 5.

## 4. 검수 패킷

```
python tools/make_review_prep.py                                    # docs/reviews/REVIEW_검수패킷_준비표_v0.1.md
python tools/ingest_condition_gold_reviews.py --split development   # 검수 결과 검증·반영
python tools/ingest_condition_gold_reviews.py --split evaluation
```

- 준비표의 개발용 30건에는 원문·링크·기존 후보·확인 포인트가 있고, 평가용 20건은 블라인드라 원문·링크만 있다.
- 검수는 `condition_review.jsonl`·`logic_review.jsonl`을 고친다(CSV는 읽기용). 가이드는 `docs/condition/CONDITION_GOLDSET_REVIEW_GUIDE_V1.md`.
- 반영 뒤 `build.py export`를 다시 하고, 판정 영향은 아래 5·6으로 본다.

## 5. 규칙 선택지별 판정 영향

```
python tools/graphrag/rule_options_impact.py   # data/eval/rule_options_impact.json, 선택지마다 한 줄 출력
```

- 회의 결정 시트(`docs/meetings/MEETING_판정규칙_결정시트_2026-11-27.md`)의 "바뀌는 것" 숫자를 만든다.
- 모집 중 공고 × 무작위 프로필 300개(시드 고정)와 대표 프로필 6개로, 선택지 하나만 바꿨을 때 판정·조건이 바뀐 수를 센다. 몇 분 걸린다.
- 선택지는 `tools/graphrag/evaluator.py`의 `RuleOptions`다. 기본값이 지금 동작이고, 코드에서 바꿔 볼 때는:

```python
from graphrag.evaluator import RuleOptions, evaluate_notice
opts = RuleOptions(a1_kstartup_region="hard")
evaluate_notice(notice, profile, rg, opts)        # 또는 Engine().evaluate_all(profile, opts=opts)
```

| 필드 | 결정 시트 | 선택지(첫 값 = 기본) |
|---|---|---|
| `c1_pre_founder_not_in_options` | C-1 | `unsat`, `unknown` |
| `c2_business_age_all_options` | C-2 | `unknown`, `satisfied`, `drop` |
| `c3_age_all_options` | C-3 | `satisfied`, `unknown` |
| `c4_applicant_all_options` | C-4 | `satisfied`, `flag`, `unknown` |
| `c6_bizinfo_org_region` | C-6 | `soft`, `drop` |
| `a1_kstartup_region` | A-1 | `soft`, `hard` |
| `a3_pre_founder_missing_with_age` | A-3 | `unsat`, `unknown` |
| `a6_unreviewed_group` | A-6 | `flag`, `unknown` |

회의에서 정하면 `RuleOptions`의 기본값을 바꾸고 `tools/test_graphrag.py`의 `RuleOptionTests`에 사례를 더한다.

## 6. 평가기 회귀 확인

```
python tools/graphrag/verdict_hash.py before.json     # 고치기 전
python tools/graphrag/verdict_hash.py after.json      # 고친 뒤 → 두 파일의 sha256이 같아야 한다
python tools/graphrag/verdict_hash.py out.json --profiles 50 --gold <검수 정답 복사본 폴더>
```

- 고정 시드 프로필 150개 × 전체 공고(+ 합성 검수 조건 7개)의 판정·이유·조건 상태를 해시 하나로 줄인다. 리팩터링처럼 **판정이 바뀌면 안 되는** 수정에 쓴다.
- 검수가 진행 중이면 정답 폴더가 바뀌어 해시도 바뀐다. 전후 비교 동안은 `--gold`로 같은 복사본을 쓴다.
- 일부러 규칙을 바꿨다면 해시는 달라진다. 바뀐 건수는 5의 영향 계산이나 `build.py compare`로 본다.

## 6-1. 평가 결과를 MLflow에 남기기 (2026-11-29 추가)

사용자 결정(2026-11-28, 팀 검토 전): 우선 로컬 MLflow 서버에 남긴다. 2026-12-01부터 DagsHub에도 옮긴다(아래 "DagsHub로 옮기기").

```powershell
uv sync --group eval                     # mlflow(기본 설치에는 없음)
.venv\Scripts\mlflow server --backend-store-uri sqlite:///data/mlflow/mlflow.db --artifacts-destination data/mlflow/artifacts --host 127.0.0.1 --port 5000
.venv\Scripts\python tools/eval_mlflow.py --role baseline     # 다른 창에서. 화면: http://127.0.0.1:5000
.venv\Scripts\python tools/eval_mlflow.py --suite extraction --dry-run   # MLflow 없이 남길 내용만 보기
```

| suite | 무엇을 재나 | 사례(case_id) |
|---|---|---|
| `extraction` | 개발용 정답 30건 조건 추출, 규칙 추출기 v1 기준선(P·R·F1, 논리) | 공고 30건 |
| `extraction_queue` | 같은 정답으로 검수 큐 자동 후보(규칙·LLM) | 공고 30건 |
| `verdict` | 파일럿 라벨 B 대 서비스 판정(일치율·kappa·가능 오판·놓침). 라벨이 없으면 건너뛴다 | 공고 |
| `retrieval` | 검색 평가셋 v1 qrels 대비 bm25·dense·rrf(Recall@5·P@5·nDCG@10·부정 질의 오탐). 첨부 추출 엔진·정리층 스냅숏·색인 청크 수를 파라미터로 남긴다. 질의 임베딩에 OPEN_API를 쓴다(1센트 미만). 색인 폴더는 `RAG_INDEX_DIR` | 질의 48개 × 방법 3 |
| `crag_answer` | `crag`에 설명 모델까지 켠 것(`LLM_ALLOW_EXTERNAL_ANSWER=1`을 이 실행에서만 켠다). 답이 근거에 맞는지 코드로 센다: 결과 비율(답함·원문만·거절·안전 문구), 부정 질의에 답한 수, 근거 표시([id])가 붙은 문장 비율, 인용 공고가 검색 평가셋에서 관련인 비율, 답 속 숫자가 인용 원문(공고 제목 포함)에 그대로 있는 비율, 결과 보장 표현 수. 같은 모델 계열로 채점하면 자기 답을 후하게 볼 수 있어 모델 채점은 쓰지 않는다. 답변 문장은 기록하지 않는다 | 질의 48개 |
| `crag` | 공고 질의 에이전트 CRAG(기본 v2) 근거 선별·거절 F1, 지연·토큰. `MODELS_CONFIG=config/models.eval_openai.yaml`(gpt-6-luna)로 돈다. 외부 모델 비용이 있어 기본 묶음에서 빠지고 `--suite crag`로만 돈다(48문항 1회 약 13만 입력 토큰) | 질의 48개 |

- run마다 `suite`·`system_variant`·`schema_version`·`git_sha` 파라미터, 지표(`micro.f1`, `case_count` 등), `baseline_role` 태그, `summary.json`·`per_case.json`을 남긴다.
- 기록은 `data/mlflow/`(git 제외)에 쌓인다. 원문·첨부·사용자 조건·라벨 원본은 남기지 않는다(판정 라벨은 공고별 개수만).
- 기록 주소는 `MLFLOW_TRACKING_URI`로 바꾼다. DagsHub에 바로 남기려면 주소와 `MLFLOW_TRACKING_USERNAME`·`MLFLOW_TRACKING_PASSWORD`만 바꾼다.
- **DagsHub로 옮기기**(사용자 결정 2026-12-01, 팀 검토 전): 로컬에 남긴 뒤 `python tools/mlflow_migrate.py`(먼저 `--dry-run`). `.env`의 `DAGS_HUB_TRACKING_URI`·`DAGS_HUB_TRACKING_USERNAME`·`DAGS_HUB_TOKEN`을 읽는다. 끝난 run만, 이미 옮긴 run은 건너뛰고(`migrated_from` 태그), 옮기다 끊긴 원격 run은 지우고 다시 옮긴다. 저장소 `mle-01-final-team2`는 **공개**라 누구나 기록을 본다. 원문·첨부·답변 문장을 기록에 넣지 않는 규칙을 지킨다.
- 2026-11-29 첫 기록(baseline): 추출 F1 0.123, 큐 후보 F1 0.068, 판정 일치율 0.633(6건, kappa 0.0).
- `--label`은 run 이름 끝과 `label` 파라미터에 붙는다(예: `--suite retrieval --label kordoc`). 같은 git 커밋에서 데이터만 바꾼 run을 구분할 때 쓴다.
- 2026-11-30 첨부 추출본 비교(`retrieval`, 같은 원본·같은 qrels): 서비스 검색(rrf) nDCG@10 0.676 → 0.698, 엄격 Recall@5 0.396 → 0.430, P@5 0.82 → 0.83(builtin → kordoc). 질의 40개 중 27개 좋아짐·13개 나빠짐, 짝지은 순열 검정 p 0.17이라 "나빠지지 않았고 조금 좋아졌다" 수준. 자세한 값은 `data/eval/retrieval_eval_v1_20261130_builtin_vs_kordoc.json`.
- 같은 날 보강 판정(qrels v1.1, `data/eval/retrieval/v1_1/`)으로 다시 잼: rrf nDCG@10 0.648 → 0.671, 엄격 Recall@5 0.369 → 0.399. 벡터 단독 개선은 판정 없는 공고 효과였다(0.531 → 0.536). 검수 큐 규칙 후보 오탐 116 → 73(F1 0.050 → 0.062). CRAG v2는 두 번씩 돌려 평균이 근거 F1 0.809 대 0.803, 거절 F1 0.879 대 0.882로 실행 편차 안이다. 모아 둔 값: `data/eval/compare_attachments_builtin_kordoc_20261130.json`.
- 정리층만 바꿔 끼워 비교할 때는 `EVAL_ATTACHMENT_ENGINE`로 실제 추출본을 적는다(파라미터 `attachment_engine`은 기본으로 추출 폴더를 읽는다).
- `crag`는 `CRAG_REPEAT=3`이면 같은 설정을 세 번 돌려 평균 지표와 `sd.*`(표준편차), `stability.abstain_flip_share`(실행마다 거절 여부가 바뀐 질의 비율), `stability.kept_change_share`(근거로 고른 공고가 바뀐 비율)를 남긴다. `NOTICE_QA_GRADE_VOTES=2`는 근거 판정을 두 번 받아 합치는 실험 설정이다(기본 1).
- 2026-12-01 결과:
  - 검수 큐 규칙 후보는 서류 이름(등록증·확인서·인증서)을 인증 조건으로 잡지 않고, 근거 법령("「중소기업기본법」에 따른 중소기업")을 조건 문구에 넣게 고쳐 F1 0.062 → 0.110이 됐다(TP 6 → 10, 오탐 73 → 55).
  - 검색 섞기 72가지·로컬 재정렬 모델은 nDCG@10 +0.013 이하라 기본값을 유지한다(`data/eval/retrieval/v1_1/tuning_20261201.json`).
  - 검수 큐 규칙 후보에 사업 형태·업종·지역 소재 문구 규칙을 더하고(EVAL-6) 변환의 중복·표기 차이를 보정해 F1 0.110 → 0.309(맞힘 10 → 28, 오탐 55 → 37). 나눠 잰 값 `data/eval/gold30_queue_rules_ablation_20261201.json`, 남은 채점 문제는 `docs/meetings/MEETING_조건추출_채점규칙_결정시트_2026-12-01.md`.
  - 답변 포함 CRAG(`crag_answer`, 3회): 근거 F1 0.822, 거절 F1 0.919(sd 0.031). 답함 78.5%·거절 18.1%·원문만 3.5%·안전 문구 4.2%. 근거 표시가 붙은 문장 54.1%, 인용 공고 관련 86.5%, 숫자 근거 98.4%, 결과 보장 표현 0. 부정 질의 8개 중 답한 것은 3회 합쳐 1번. 질문당 지연 p50 5.4초·p95 53.7초, 입력 12.5만·출력 1.3만 토큰(1회).
  - 답변 포함 CRAG, 설명 지시문 notice-qa-v0.3(2026-12-01, 3회): 근거 F1 0.835, 거절 F1 0.924(sd 0.025). 답함 81.3%·거절 18.8%·안전 문구 3.5%. 근거 표시가 붙은 문장 77.3%(sd 0.023, 같은 잣대의 v0.2 1회는 62.7%), 인용 공고 관련 87.0%, 숫자 근거 100%, 결과 보장 표현 0, 부정 질의에 답한 것 0. 질문당 지연 p50 4.9초·p95 16.5초. 위 v0.2 줄의 54.1%는 공고명 속 「[부산] …」 대괄호에서 문장을 잘못 끊어 낮게 센 값이다. 아직 [id]가 없는 문장은 "어떤 공고를 말씀하시는지 단정하기 어렵습니다" 같은 되묻기·판단 보류 문장이다.
  - CRAG 판정 1번×3회: 근거 F1 0.814, 거절 F1 0.880(sd 0.007), 거절이 바뀐 질의 2/48. 판정 2번×3회: 0.821, 0.897(sd 0.031), 3/48에 입력 토큰 2배라 넣지 않았다.

## 6-2. 평가 회귀 게이트 (2026-11-29 추가, CI `tools-tests`의 한 단계)

```bash
python tools/eval_gate.py            # 기준선(baselines/eval_gate.json)과 비교, 실패하면 종료 코드 1
python tools/eval_gate.py --update   # 판정이 바뀌는 게 맞는 변경이면 기준선을 다시 만들어 같은 PR에 넣는다
```

- 저장소에 있는 데이터만 쓴다: 개발 정답 30건의 규칙 추출 F1, 정답 30건 × 고정 프로필 8개의 판정 스냅숏
- 실패: F1 하한(0.10) 미만, 기준선 대비 0.02 넘게 하락, **ELIGIBLE이 새로 생김(안전 게이트)**, 사례 수·정답 공고 누락, 새 사전 점검 오류
- 경고: 그 밖의 판정 변화, 공고별 F1 하락. CI 실행 요약(Summary)에 표로 나온다
- 기준선은 **깨끗한 체크아웃**에서 만든다. 로컬 전용 검수 결과(`data/reviews`)가 판정에 붙어 CI와 달라질 수 있다

## 6-3. K-Startup 첨부를 사람이 받아 넣기 (2026-12-03 추가)

사용자 결정(2026-12-03, 팀 검토 전): K-Startup은 robots.txt가 첨부 경로(`/afile*/`)와 공고 화면 자동 수집을 금지하므로 도구는 사이트에 접속하지 않는다. 사람이 공고 화면의 '다운로드'로 받은 파일만 읽는다.

```powershell
.venv\Scripts\python tools/import_kstartup_attachments.py --todo   # 접수 중 공고·상세 주소·넣은 파일 수
# 공고 화면에서 공고문(HWP·HWPX·PDF)을 받아 data\kstartup\documents\attachments\manual_inbox\<공고번호>\ 에 넣는다
.venv\Scripts\python tools/import_kstartup_attachments.py          # 새 파일만 옮겨 적고 글을 읽는다
```

- 공고번호는 상세 주소의 `pbancSn` 값이다. 폴더 대신 `<공고번호>_파일이름.hwp`로 inbox에 바로 넣어도 된다
- 읽은 결과는 `data/kstartup/attachment_extractions/manual/`에 쌓이고, 다음 정리층(`tools/preprocess_notices.py`, 매일 파이프라인)부터 그 공고의 검색 청크(`att_eligibility` 등)·요건 후보에 들어간다. 같은 공고문을 HWP·PDF로 함께 넣어도 같은 글은 한 번만 들어간다
- 서버에서는 같은 inbox 폴더에 파일을 올리면 매일 파이프라인이 읽는다(`kstartup_manual_attachments` 단계). 원본·추출 텍스트는 로컬 전용(git 제외)

## 7. 시험과 CI

```
python -m unittest tools.test_graphrag tools.test_graph_ops
python -m unittest tests.test_api tests.test_agent tests.test_condition_evaluation tests.test_condition_extractor tests.test_g2b_normalization tests.test_normalize_support_data
ruff check tools/graphrag tools/check_graph_neo4j.py tools/sync_graph_neo4j.py tools/test_sync_graph.py --select F,E9
```

- CI(`.github/workflows/tools-tests.yml`)는 PR과 main 푸시마다 위 시험과 ruff를 돌린다. DB·비밀값은 쓰지 않는다.
- `tests/`의 나머지 파일(`test_condition_inputs`, `test_condition_logic` 등)은 로컬 전용 데이터(`data/condition_inputs/v1/`, `api_samples/normalized/`)가 있어야 해서 CI에 넣지 않았다.
- `test_api`·`test_agent`는 서버 의존성(fastapi, httpx, langgraph 등)이 없으면 건너뛴다. 로컬에서 돌리려면 `requirements-dev.txt`를 설치한다.
