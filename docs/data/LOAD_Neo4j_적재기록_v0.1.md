# Neo4j 적재 기록 (v0.1)

> 지원각 · 근거 it(2팀) · 2026-11-25 · 대상 인스턴스: 우리 전용 Aura(`4fcaaade`)
> 이 문서는 **무엇을 어떤 순서로 올렸고, 어떻게 다시 올리고, 올린 뒤 무엇을 확인했는지**를 남긴다. 수치는 2026-11-25에 DB를 읽기 전용으로 조회해 센 값이다. 적재 코드는 PR #14·#15에 있다.
> **2026-11-27 현재:** 판정 규칙 결정을 팀 승인 후 Aura에 반영해 **저장소 빌드와 Aura가 같다**(노드 30,678·관계 57,631, §10). V0~V25 점검은 모두 기대값이다(실행 기록 `docs/ontology/evidence/check_graph_neo4j_20261127_after_sync.txt`). §5·§6의 수치는 2026-11-25 첫 적재 기준이다.

## 1. 요약

| 항목 | 내용 |
|---|---|
| 적재 상태 | **구조화 필드로 만든 요건까지 적재 완료.** 노드 31,506개, 관계 55,903개, 유일 제약 10개. 2026-11-26~27 추가 법령·정의·개념·별표 연결 적재 후 노드 32,605개, 관계 56,999개(§추가 적재). 2026-11-27 판정 규칙 결정 반영 후 노드 30,678개, 관계 57,631개로 저장소 빌드와 같다(§10) |
| 적재 전 상태 | 노드 0, 관계 0, 제약 0(신규 인스턴스). Supabase도 비어 있음(공개 테이블·계정·버킷 0) |
| 적재 방법 | `tools/sync_graph_neo4j.py`(2026-11-27부터, 옛 `load_graph_neo4j.py`·`load_graph_partial.py`를 대신한다). 저장소 빌드와 DB를 비교해 새로·바뀐 것만 `MERGE`하고, `--prune`을 주면 DB에만 있는 요건·조건을 지운다. 기본은 읽기 전용 비교 |
| 적재하지 않은 것 | 본문에서 읽은 조건 17,253건(검수 전), 공고의 법령 인용 `CITES` 543건, 정의의 판정 기준(`rule_json`) |
| 소요 | 단계별 약 8초 안팎. 전체를 다시 올려도 1분 미만 |

## 2. 입력과 생성

| 입력 | 만드는 법 | 비고 |
|---|---|---|
| `data/graph/nodes.jsonl`, `edges.jsonl` | `python tools/graphrag/build.py export`(약 6초) | `.gitignore` 대상. 정리층(`data/cleaned/20261124`)과 개념·법령 사전에서 만든다 |
| 개념·법령·정의 | `tools/graphrag/concepts_laws.py`가 export에 포함 | 신청자 유형 24개·인증 7개, 법령 44문서·조문 2,325·별표 59(`data/지원사업_법령/`), 법령 원문 정의 23개(검수 확인 22) |
| 보류 목록 | `data/graph/law_citations_pending.jsonl` | 공고가 법령·조문을 인용한 543건. 요건 노드가 본문에서 만들어진 뒤에 `Requirement-[:CITES]->조문`으로 잇는다 |
| 제약 | `docs/submission/ontology/schema.cypher`의 `CREATE CONSTRAINT` | 적재 단계가 해당 레이블의 제약만 먼저 건다 |

## 3. 단계와 순서

순서는 `meta` → `laws` → `requirements`다. 뒤 단계가 앞 단계의 노드를 가리키기 때문이다.

| 단계 | 레이블 | 관계 | 선행 조건 |
|---|---|---|---|
| `meta` | Notice, Organization, SupportCategory, Concept(지역·신청자 유형·인증·특수 집단) | ANNOUNCED_BY, EXECUTED_BY, IN_SUPPORT_CATEGORY, WITHIN, MEMBER_OF, SUCCEEDED_BY, IS_A | 없음 |
| `laws` | ExternalLaw, LawArticle, LawAppendix, Definition | PART_OF, DEFINED_BY, CITES_LAW | `meta`(DEFINED_BY가 개념을 찾는다) |
| `requirements` | Requirement, Condition | HAS_REQUIREMENT, HAS_CONDITION, ABOUT | `meta`(ABOUT이 개념을 찾는다) |

2026-11-25 적재 순서: ① `meta` 중 지역 개념·공고·기관·분야(노드 6,855, 관계 11,533) → ② `meta`와 `laws` 다시(개념 27개 추가, 법령·정의 추가) → ③ `requirements`. 같은 단계를 한 번 더 실행해도 건수가 늘지 않는 것을 확인했다(멱등).

## 4. 실행 방법

사전 준비
- `.env`에 `NEO4J_URI`(`neo4j+s://<id>.databases.neo4j.io`, **`://`가 있어야 한다**), `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`
- 사내망에서 인증서 오류(`self-signed certificate in certificate chain`)가 나면 `pip install truststore`(스크립트가 있으면 자동으로 쓴다)

```powershell
python tools/sync_graph_neo4j.py --offline                     # DB 없이 파일 검증과 건수만
python tools/sync_graph_neo4j.py --build                       # build.py export로 다시 만들고 DB와 비교(읽기 전용)
python tools/sync_graph_neo4j.py --show 10 --report plan.json  # 바뀌는 예시 10개씩, 계획을 JSON으로 저장
python tools/sync_graph_neo4j.py --apply --confirm-host <NEO4J_URI의 호스트>      # 새로·바뀐 것만 쓴다(지우지 않음)
python tools/sync_graph_neo4j.py --apply --prune --confirm-host <호스트>          # DB에만 있는 요건·조건까지 지운다
python tools/check_graph_neo4j.py --save after.json --check-definitions          # 읽기 전용 점검 + 스냅숏
```

동작
- 시작할 때 판정 옵션(`evaluator.DEFAULT_OPTIONS`)을 출력한다. 적재 파일이 어느 판정 기준으로 만들어졌는지 기록에 남기기 위해서다.
- 파일을 먼저 검증한다(중복 노드·중복 관계·끝점 없는 관계·시그니처 위반). 하나라도 있으면 종료 코드 2.
- DB를 `READ_ACCESS` 세션으로 읽어 노드는 키로, 관계는 (시작, 유형, 끝)으로 비교한다. 결과는 새로·바뀜·같음과 DB에만 있는 것(지울 후보)이다.
- `--scope meta laws requirements`로 범위를 줄일 수 있다(기본은 전체). 순서는 늘 제약 → 노드 → 관계 → (prune) 관계 삭제 → 노드 삭제다. 노드는 `MERGE (n:레이블 {키})`이고 지역 개념에는 보조 레이블 `Region`을 붙인다.
- `--with-rules`는 `definition_rules.json`의 판정 기준(`rule_json`)을 정의 노드 속성으로 함께 올린다.

안전 장치
- 기본은 비교만 하고 쓰지 않는다. `--apply`에는 접속 대상 호스트를 `--confirm-host`로 다시 입력해야 한다(다르면 종료 코드 4).
- 지우기는 `--prune`일 때만, `--prune-labels`(기본 Requirement·Condition)의 노드만 지운다. 검수 요건(`reviewed=true` 또는 `status=reviewed_excerpt`)은 지우지 않는다. 지울 노드·관계 합계가 `--max-delete`(기본 5,000)를 넘거나 같은 키를 다른 레이블이 쓰면 쓰지 않고 종료 코드 3.
- DB에만 있는 속성은 기본으로 남기고 건수만 보고한다. `--drop-extra-props`를 주면 속성까지 파일과 똑같이 바꾼다.
- 파일의 공고 수집일(`fetched_at`, 날짜)이 DB보다 오래돼 공고 값이 뒤로 가면 `--apply`가 멈춘다(종료 코드 3). 일부러 되돌릴 때만 `--allow-older`(2026-12-01, §14).
- 쓴 뒤 DB를 다시 읽어 비교하고 V0~V25 점검을 돌린다. 아직 다르거나 0이어야 하는 점검이 실패하면 종료 코드 5.
- 옛 도구로 하던 단계 적재(`--stage`)와 일부 적재(`--select`)는 `--scope`와 비교 결과로 대신한다. 같은 파일을 다시 넣어도 결과가 같다(멱등).

### 이미 적재된 DB를 점검할 때 (2026-11-26 추가)

```powershell
python tools/check_graph_neo4j.py --save before.json --check-definitions   # 읽기 전용 점검 + 스냅숏 저장
python tools/check_graph_neo4j.py --compare before.json                     # 적재 전후 차이
```

- `check_graph_neo4j.py`는 쓰지 않는다. 레이블·관계 건수, V0~V25, 정의·법령 점검(D1 조문 없는 정의, D2 옛 형식 링크), 개념 → 정의 → 조문·별표 → 법령 경로 수를 본다. 0이어야 하는 점검이 실패하면 종료 코드 1이고, 알려진 값(V15 1,294, V16a 34, V17 2, V25 4)이 바뀌면 경고만 한다. V9는 2026-11-27부터 0이어야 하는 점검이다(이전 알려진 값 546, V15는 330). 같은 쿼리가 `docs/submission/ontology/schema.cypher`에 있다(시험이 일치를 확인).
- 2026-11-26 dry-run에서 찾은 차이: 처음 적재한 정의 5개(창업기업·예비창업자·초기창업기업·청년창업기업·중장년창업기업)에 `source` 속성이 없다(파일은 `local_law_text`). 동기화 도구로 맞출 수 있다(승인 전).
- 아래 §5~§9의 명령(`load_graph_neo4j.py`, `load_graph_partial.py`)은 그때 쓴 기록이다. 두 도구는 2026-11-27에 `sync_graph_neo4j.py`로 합쳐 지웠다.

## 5. 적재 결과 (2026-11-25 첫 적재)

지금 Aura 건수는 맨 위 안내와 `docs/ontology/evidence/check_graph_neo4j_20261127.txt`를 본다.

노드 31,506개

| 종류 | 건수 | 종류 | 건수 |
|---|---:|---|---:|
| Condition | 17,366 | LawAppendix | 40 |
| Requirement | 5,900 | Concept(신청자 유형 18·인증 7·특수 집단 2) | 27 |
| Notice | 5,116 | ExternalLaw | 26 |
| Organization | 1,399 | SupportCategory | 19 |
| LawArticle | 1,286 | Definition | 6 |
| Concept:Region(지역) | 321 | | |

관계 55,903개

| 종류 | 시작 → 끝 | 건수 |
|---|---|---:|
| HAS_CONDITION | Requirement → Condition | 17,366 |
| ABOUT | Condition → Concept(신청자 유형·인증) | 14,980 |
| HAS_REQUIREMENT | Notice → Requirement | 5,900 |
| ANNOUNCED_BY | Notice → Organization | 5,116 |
| IN_SUPPORT_CATEGORY | Notice → SupportCategory | 5,116 |
| ABOUT | Condition → Region | 4,786 |
| PART_OF | LawArticle → ExternalLaw | 1,286 |
| EXECUTED_BY | Notice → Organization | 947 |
| WITHIN | Region → Region(행정 상위) | 284 |
| PART_OF | LawAppendix → ExternalLaw | 40 |
| MEMBER_OF | Region → Region(권역·묶음) | 35 |
| SUCCEEDED_BY | Region → Region(행정 분할 후계, 미검수) | 35 |
| CITES_LAW | Definition → LawArticle | 6 |
| DEFINED_BY | Concept → Definition | 4 |
| IS_A | Concept → Concept(소기업·중기업 → 중소기업) | 2 |

유일 제약 10개: `notice_id`, `org_id`, `category_id`, `concept_id`, `req_id`, `cond_id`, `law_id`, `article_id`, `appendix_id`, `def_id`.

요건 5,900개는 모두 K-Startup·기업마당 구조화 필드로 만든 `structured_only`다(`AND/assumed` 4,786, 예비창업자 허용 업력 `OR/explicit` 1,114). 조건 17,366개의 속성은 `applicant_type IN` 5,074, `region WITHIN` 4,786, `founder_age BETWEEN` 3,822, `business_age LT` 2,330, `business_age`(operator 없음) 1,354다.

## 6. 적재 후 점검 (2026-11-25 첫 적재, 설계서 5.4의 점검 쿼리. 2026-11-27 V0~V25 결과는 실행 기록 파일)

| 점검 | 결과 |
|---|---|
| V1 scheme이 다른 개념 사이의 `IS_A`·`WITHIN`·`MEMBER_OF` | 0 |
| V2 `IS_A`·`WITHIN`·`MEMBER_OF` 순환 | 0 |
| V4 고아 조건 | 0 (고아 요건도 0) |
| V5 근거(`evidence`) 없는 `HAS_REQUIREMENT`·`HAS_CONDITION` | 0 |
| V8 행정 `WITHIN` 상위가 둘 이상인 지역 | 0 (`MEMBER_OF` 분리 전 32) |
| V9 `ABOUT` 없는 개념형 조건 | 546. 전부 신청 대상이 `일반기업` 하나뿐인 K-Startup 조건이다(개념이 없어 `about_pending=true`). `about_pending=false`인데 `ABOUT`이 없는 조건은 0 |
| 지역 조건이 지역이 아닌 개념을 가리킴 | 0 |
| 끝점이 없는 간선 | 0 (적재 전 파일 검증에서도 0) |
| 기관이 없는 공고 | 0 |
| 멱등성(VAL-09) | 같은 단계를 한 번 더 실행해도 노드·관계 건수 동일 |

경로 질의 확인
- 장안구 → 수원시 → 경기도 → 전국 (3 hop, `WITHIN`)
- 광주 남구 → 광주(구) (`MEMBER_OF`)
- 중소기업 → 정의 → 중소기업기본법 제2조 → 중소기업기본법 (3 hop, `DEFINED_BY`·`CITES_LAW`·`PART_OF`)
- 금천구(코드표 누락 보완 지역) 존재, 인천 중구 → 제물포구·영종구(`SUCCEEDED_BY`, `partial`)
- 성동구 사업장이 지역 조건을 충족하는 모집 중 공고 후보를 `[:WITHIN|MEMBER_OF*0..3]`로 조회

## 7. 알아 둘 점

- **공고 330건에는 요건이 없다.** 지역 조건이 없는 기업마당 공고이고 본문 요건은 아직 추출하지 않았다(`bizinfo_no_region_condition`).
- **`ABOUT` 546개가 비어 있다**(위 V9). "일반기업"은 중소기업과 같다고 볼 수 없어 개념을 만들지 않았다.
- 청년창업기업·중장년창업기업 정의는 같은 이름의 개념이 없어 `DEFINED_BY`가 없다(정의 6개 중 4개만 연결).
- 지역 후계 관계(`SUCCEEDED_BY` 35개)는 코드표의 후보 대응이며 검수 전이다.
- 적재 중 `IS_A` 관계 타입이 아직 없다는 DB 경고가 한 번 나올 수 있다. 점검 쿼리가 참조하는 이름일 뿐 문제가 아니다.
- Aura Free 한도(노드 20만, 관계 40만) 대비 노드 15.8%, 관계 14.0%다. 인스턴스 등급이 다르면 한도도 다르다.
- 삭제·초기화 스크립트는 일부러 두지 않았다. 처음부터 다시 올려야 하면 팀 합의 후 Aura 콘솔에서 인스턴스를 초기화한 뒤 위 순서로 다시 적재한다.
- `.env` 값에서 `://`가 빠지면(`neo4j+s4fcaaade...`) 모든 도구가 접속하지 못한다. 2026-11-25에 이 문제가 있어 고쳤다.

## 8. 아직 올리지 않은 것과 다음 단계

| 항목 | 이유 | 조건 |
|---|---|---|
| 본문에서 읽은 조건 17,253건 | 전부 `unreviewed`(검수 전) | 정답 라벨 파일럿 후 검수된 것만 |
| `CITES`(요건 → 조문) 543건 | 본문 요건 노드가 아직 없다 | 본문 요건 적재 후 `law_citations_pending.jsonl`로 연결 |
| 정의의 `rule_json` | 법령 원문 확인 전 | 중소기업·창업기업 정의부터 |
| 청년·중장년창업기업 개념 | 이름이 같은 개념이 없다 | 팀 결정(개념 신설 또는 근사 연결) |
| `Program`·`Track`·`Attachment` | 요건 추출 전 | 통합공고 854건이 트랙 후보 |

## 9. 변경 이력

| 일자 | 내용 |
|---|---|
| 2026-11-25 | 적재 전 정규화 정리(PR #14): 지역 코드표 318행, `MEMBER_OF` 분리, `region_source`, `TEXT_ONLY`, Condition `operator` |
| 2026-11-25 | 적재 스크립트와 1단계 적재(PR #15). 이어서 개념·법령·정의·`ABOUT`을 추가하고 `laws`·`requirements` 단계를 적재 |
| 2026-11-26~27 | 법령 18문서·정의·개념 추가 적재, 부분 적재·점검 도구(`load_graph_partial.py`, `check_graph_neo4j.py`), 정의 → 위임 별표 4건(아래 추가 적재 절) |
| 2026-11-27 | 지난 숫자 정리, `schema.cypher` 점검 쿼리를 V0~V25로 맞춤, 저장소와 Aura 차이 기록(§10) |

## 추가 적재: 법령 18문서 (2026-11-26)

| 항목 | 값 |
|---|---|
| 대상 | 데이터명세서 v0.3의 추가 법령 9종 + 시행령 9종 = 18문서, 조문 1,039개, 별표·서식 19개 |
| 방법 | `concepts_laws.laws()`에서 18문서만 골라 `tools/load_graph_neo4j.py --stage laws --graph-dir <추가분> --apply --allow-existing`. 전체 export는 다시 하지 않았다 |
| 사전 점검 | 같은 `law_id`·`article_id`·`appendix_id`를 가진 기존 노드 0개(읽기 전용 조회). 파일 검증: 중복 0, 끝점 없는 간선 0, 시그니처 위반 0 |
| 적재 | 노드 1,076(`ExternalLaw` 18, `LawArticle` 1,039, `LawAppendix` 19), 관계 `PART_OF` 1,058. 쓰기 트랜잭션 7회, MERGE만 사용 |
| 적재 후 합계 | 노드 32,582, 관계 56,961, 유일 제약 10. `ExternalLaw` 44, `LawArticle` 2,325, `LawAppendix` 59, `PART_OF` 2,384 |
| 점검 | 법령에 안 붙은 조문·별표(V14) 0, `PART_OF` 둘 이상 0, 조문 `law_id`와 법령 불일치 0, 조문 없는 법령 0, `article_id` 중복 0 |
| 남은 것 | 정의 노드는 아래 "추가 적재: 정의 10개"에서 연결했다 |

적재 스크립트의 자체 점검은 "기대 18, 실제 44"처럼 표시한다. 기대값을 이번 묶음 건수로, 실제값을 DB 전체 건수로 비교하기 때문이며, 실제값은 기존 + 추가와 정확히 같다.

## 추가 적재: 추가 법령 정의 10개 (2026-11-26)

| 항목 | 값 |
|---|---|
| 원천 | `조문.jsonl`의 정의 조항을 글자 그대로 잘라 온 것(`concepts_laws.LAW_DEFS_V03`, `clause_text`). 호 단위는 딸린 목까지, 항 단위는 지정한 항까지 |
| 정의 | 장애인기업(장애인기업활동 촉진법 제2조 제2호), 이노비즈(중소기업 기술혁신 촉진법 제2조 제3호의2), 메인비즈(같은 법 제2조 제4호의2), 청년(청년기본법 제3조 제1호), 마을기업(마을기업법 제2조 제1호), 어업인(수산업ㆍ어촌 발전 기본법 제3조 제3호), 농업인(농업ㆍ농촌 및 식품산업 기본법 제3조 제2호), 자활기업(국민기초생활 보장법 제18조 제1항·제2항), 연구소기업(연구개발특구법 제2조 제6호), 중소기업협동조합(중소기업협동조합법 제3조 제1항) |
| 사전 점검 | 같은 `def_id` 기존 노드 0, 대상 조문 9개·개념 4개 모두 존재, 파일 검증 문제 0 |
| 적재 | `Definition` 10, `CITES_LAW` 10, `DEFINED_BY` 4 (MERGE) |
| 적재 후 합계 | 노드 32,592, 관계 56,975. `Definition` 16, `CITES_LAW` 16, `DEFINED_BY` 8 |
| 점검 | 조문에 안 붙은 정의 0, 조문을 둘 이상 인용한 정의 0, V14 = 0. 개념 → 정의 → 조문 → 법령 경로 8개 |
| 남은 것 | 마을기업·어업인·농업인·자활기업·연구소기업·중소기업협동조합은 대응 개념이 없어 `DEFINED_BY`가 없다(V17 = 8, 기존 2 포함). 공고 조건이 가리키는 개념은 아직 `예비창업자`뿐이라 새 정의는 본문 요건 적재 후 공고와 이어진다 |

## 추가 적재: 추가 법령 개념 6개 (2026-11-26)

| 항목 | 값 |
|---|---|
| 원천 | `concepts_laws.LAW_CONCEPTS_V03`. 지정·인정·등록이 있어야 성립하는 지위는 O-07에 따라 `CERTIFICATION`, 정의 기준만으로 성립하는 것은 `APPLICANT_TYPE` |
| 개념 | `CERTIFICATION:마을기업`(제11조 지정), `CERTIFICATION:자활기업`(제18조제2항 인정), `CERTIFICATION:연구소기업`(제9조의3제2항 등록), `APPLICANT_TYPE:어업인`, `APPLICANT_TYPE:농업인`, `APPLICANT_TYPE:중소기업협동조합`(협동조합 기본법의 `협동조합`과 별개) |
| 사전 점검 | 같은 `concept_id`·같은 이름의 기존 개념 0, 대상 정의 6개 존재, 파일 검증 문제 0. 공고 조건의 미매핑 선택지는 `일반기업`뿐이라 기존 `ABOUT`에는 영향 없음 |
| 적재 | `Concept` 6, `DEFINED_BY` 6 (MERGE) |
| 적재 후 합계 | 노드 32,598, 관계 56,981. `Concept` 354(신청자 유형 21·인증 10·특수 집단 2·지역 321), `DEFINED_BY` 14 |
| 점검 | V17(개념에 안 붙은 정의) 8 → 2(청년창업기업·중장년창업기업), 개념 ID 중복 0, IS_A·WITHIN 순환 0, 개념 → 정의 → 조문 → 법령 경로 14개, 고립 개념 15 → 11 |
| 남은 것 | 새 개념을 가리키는 공고 조건(`ABOUT`)은 없다. 본문·첨부 요건 적재 때 연결한다 |

## 추가 적재: 기존 법령 정의 7개 (2026-11-26)

| 항목 | 값 |
|---|---|
| 원천 | `concepts_laws.LAW_DEFS_V02`. 용어 사전에 개념은 있었지만 정의 노드가 없던 신청자 유형. 조문 원문을 글자 그대로 잘라 온다 |
| 정의 | 소상공인(소상공인기본법 제2조 제1항·제2항, 3년 유예 포함), 중견기업(중견기업법 제2조 제1호), 벤처기업(벤처기업법 제2조의2 제1항, 제2조제1항이 요건 조항을 가리킴), 여성기업·사회적기업·협동조합·1인 창조기업(각 법 제2조 제1호) |
| 사전 점검 | 같은 `def_id` 기존 0, 대상 조문 7·개념 7 존재, 대상 개념의 기존 `DEFINED_BY` 0, 기존 정의 16개 원문 해시 DB와 일치, 파일 검증 문제 0 |
| 적재 | `Definition` 7, `CITES_LAW` 7, `DEFINED_BY` 7 (MERGE) |
| 적재 후 합계 | 노드 32,605, 관계 56,995. `Definition` 23, `CITES_LAW` 23, `DEFINED_BY` 21 |
| 점검 | V17 = 2(청년창업기업·중장년창업기업), 조문 없는 정의 0, `def_id` 중복 0, 개념 → 정의 → 조문 → 법령 경로 21개, 고립 개념 11 → 5 |
| 효과 | K-Startup 신청 대상 `1인 창조기업` 조건 2,903개가 1인 창조기업법 제2조까지 이어졌다. 정의에 닿는 공고 1,252 → 3,143건(예비창업자와 겹침 1,012) |

## 수정 적재: 중소기업 정의 원문·법령 링크 (2026-11-26)

| 항목 | 값 |
|---|---|
| 원인 | 정의 검수 시트(`docs/ontology/REVIEW_법령정의_검수시트_v0.1.md`)를 만들며 찾은 두 문제. ① 중소기업 정의가 v0.1 용어 사전 문장이라 제2조 제1항 각 호(1~5호)가 `[중략]`이고 제3항(5년 유예)이 없었다. ② `ExternalLaw.source_url`이 `https://www.law.go.kr/law/{번호}` 형식이라 44개 모두 404였다 |
| 수정 | ① `concepts_laws.LAW_DEFS_V02`에 중소기업(제2조 제1항~제3항)을 넣어 조문에서 글자 그대로 자른다. ② `concepts_laws.law_url()`이 `https://www.law.go.kr/lsInfoP.do?lsiSeq={법령일련번호}`를 만든다(44개 모두 열림 확인) |
| 사전 점검 | 새 ID 0(같은 `def_id`·`law_id`만 MERGE), 파일 검증 문제 0, ExternalLaw DB 44 = 파일 44 |
| 적재 | `Definition` 1(원문 해시 `d5159658…` → `62c13e88…`, `basis_note`·`legal_term`·`source` 갱신), `CITES_LAW` 1(`article_ref` 제2조 제1항·제2항 → 제1항~제3항), `ExternalLaw` 44(`source_url`) (MERGE) |
| 적재 후 합계 | 노드 32,605, 관계 56,995(변화 없음). `Definition` 23, `CITES_LAW` 23, `DEFINED_BY` 21 |
| 점검 | 정의 23개 원문 해시 파일과 일치, 옛 형식 링크 0, 새 형식 링크 44, 조문 없는 정의 0, V17 = 2, 개념 → 정의 → 조문 → 법령 경로 21개 |

## 추가 적재: 정의 → 위임 별표 연결 (2026-11-27)

| 항목 | 값 |
|---|---|
| 원인 | 강사 피드백(2026-11-27) ④ "조건 → 개념 → 정의 → 법령·조문·별표". 법령 정의 검수(2026-11-27)에서 판정에 시행령 별표가 필요하다고 확인한 정의 4개가 별표와 이어져 있지 않았다(별표 59개는 `PART_OF`로 법령에만 연결) |
| 수정 | `concepts_laws.definitions()`가 검수 '확인' 정의의 `delegated_basis`에서 `[별표 N]`을 찾아 `CITES_LAW`(Definition → LawAppendix, `role='delegated_appendix'`)를 만든다. 관계 타입은 새로 만들지 않았다(적재 시그니처가 이미 허용) |
| 대상 | 1인 창조기업 → `LAW:280537:T0001-00`, 벤처기업 → `LAW:287501:T0001-00`, 소상공인·장애인기업 → `LAW:281337:T0003-00` |
| 사전 점검 | dry-run: 정의 4개 선택 시 새 관계 4·노드 변화 0, 법령 층 전체(노드 2,451·관계 2,432) 선택 시도 새 관계 4 외 변화 0 |
| 적재 | `load_graph_partial.py --select ids --ids "^DEF:(1인 창조기업\|벤처기업\|소상공인\|장애인기업)$" --apply` (MERGE, 사용자 승인) |
| 적재 후 합계 | 노드 32,605, 관계 56,995 → 56,999. `CITES_LAW` 23 → 27 |
| 점검 | `check_graph_neo4j.py` 정상. V25 = 4, 개념 → 정의 → 조문·별표 → 법령 경로 21 → 25, V20~V24 = 0 |

## 10. 저장소 빌드와 Aura의 차이와 해소 (2026-11-27)

2026-11-27 판정 규칙 회의 결정(`50ab53c`)이 `build.py export`에는 반영됐지만 Aura에는 아직 올리지 않았다. `python tools/graphrag/build.py export`를 다시 돌리면 커밋된 `data/graph/manifest.json`과 같은 파일이 나온다(재현 확인, 2026-11-27).

| 항목 | 저장소 빌드 | Aura | 원인 |
|---|---:|---:|---|
| Concept | 355 | 354 | 신청 대상 `일반기업` 개념 추가(이전에는 `about_pending=true` 546건, V9) |
| Requirement · HAS_REQUIREMENT | 4,936 | 5,900 | C-6: 기업마당 소관 기관 시도 964건은 자격 조건이 아니라 검색 필터 |
| Condition · HAS_CONDITION | 16,402 | 17,366 | 같은 C-6 |
| ABOUT(신청자 유형) | 18,504 | 14,980 | 신청 대상 결정 반영(`일반기업` 연결 포함, +3,524) |
| ABOUT(지역·묶음) | 3,822 | 4,786 | C-6(−964) |
| 노드 · 관계 합계 | 30,678 · 57,631 | 32,605 · 56,999 | |

- 저장소 버전은 DB에 올려야 V0~V25를 돌릴 수 있어 **아직 점검하지 않았다.** 파일 검증(중복 노드·끝점 없는 간선·시그니처 위반)은 0이다. 올리면 V9 알려진 값 546은 0이 될 것으로 본다.
- 옛 적재 도구에는 지우기가 없어 다시 MERGE해도 C-6으로 빠진 요건·조건 964개씩이 Aura에 남았다. 그래서 2026-11-27 `tools/sync_graph_neo4j.py`로 바꿨다. 지울 목록을 먼저 보여 주고 `--apply --prune`일 때만 지운다.
- 읽기 전용 비교 결과(2026-11-27, 쓰기 없음): 노드 새로 1(`APPLICANT_TYPE:일반기업`)·바뀜 9,664·같음 21,013, 관계 새로 3,524·같음 54,107. 바뀐 속성은 `Requirement.logic_basis` 3,822, `Condition.about_pending` 3,524, `Condition.operator` 1,354, `Notice.search_region_id` 964. 지울 것은 Condition 964·Requirement 964와 거기 붙은 관계 2,892다. DB에만 있는 속성 `Condition.about_unmapped` 3,524·`unknown_reason` 1,354는 기본으로 남긴다.
- **쓰기 시험(2026-11-27, 로컬 Neo4j 5.26 Community 일회용 컨테이너, Aura 아님):**
  - 빈 DB 첫 적재: 노드 30,678·관계 57,631·제약 10. 약 44초. 다시 비교하면 파일과 같고 V0~V25 0이어야 하는 점검이 모두 0(V9 546 → 0, V15 330 → 1,294는 경고).
  - Aura 같은 차이를 만들고 시험: 옛 요건·조건 3쌍, 검수 요건 1개, 바뀐 속성 5개, DB에만 있는 속성 5개.
  - `--apply`(prune 없음)는 속성 5개만 고치고 아무것도 지우지 않았다. `--apply --prune`은 요건·조건 3쌍과 붙은 관계 9개를 지웠고 검수 요건과 그 관계는 남겼다. `--drop-extra-props`는 DB에만 있던 속성 5개를 지웠다. 같은 명령을 다시 돌리면 "쓸 것이 없다"로 끝났다(멱등).
  - 안전 장치: 호스트가 다르면 종료 코드 4, 지울 것이 `--max-delete`를 넘으면 3, 키 없는 노드가 있으면 3(쓰지 않음)을 확인했다.
  - 시험 중 고친 것: 키 없는 DB 노드가 있으면 비교가 멈추던 오류, 검수 요건은 남기면서 그 `HAS_REQUIREMENT`는 지우려던 오류(고아가 될 뻔함). 둘 다 단위 시험을 더했다.
- **Aura 반영(2026-11-27, 팀 승인 후):**
  - 순서: `check_graph_neo4j.py --save`(반영 전 스냅숏) → `sync_graph_neo4j.py --build`(읽기 전용 비교, 위 수치와 같음을 확인) → `sync_graph_neo4j.py --apply --prune --confirm-host 4fcaaade.databases.neo4j.io` → `check_graph_neo4j.py --compare`.
  - 결과: 노드 32,605 → 30,678(−1,927), 관계 56,999 → 57,631(+632). Concept 354 → 355, Requirement·HAS_REQUIREMENT 5,900 → 4,936, Condition·HAS_CONDITION 17,366 → 16,402, ABOUT 19,766 → 22,326. 다시 비교하면 파일과 같다.
  - 점검: 결과 "정상". V9 546 → 0(이제 0이어야 하는 점검), V15 330 → 1,294(새 알려진 값). `check_graph_neo4j.py`의 기대값을 고쳤다.
  - DB에만 있던 속성 `Condition.about_unmapped` 3,524·`unknown_reason` 1,354(옛 판정 기준의 값, API·도구가 읽지 않음)는 사용자 승인 후 `--apply --prune --drop-extra-props`로 지웠다(조건 4,878개). 다시 비교하면 노드 30,678·관계 57,631이 속성까지 파일과 같다.
  - 기록: `docs/ontology/evidence/sync_graph_neo4j_20261127_apply.txt`, `docs/ontology/evidence/check_graph_neo4j_20261127_after_sync.txt`. 스냅숏은 `data/eval/aura_snapshots/`(로컬 전용).

## 11. 추가 적재: 검수 정답 v1.1 요건·조건 (2026-11-28, 사용자 결정·팀 검토 전)

| 항목 | 내용 |
|---|---|
| 대상 | 개발용 검수 정답 v1.1 최종 30건(`data/goldsets/conditions/v1.1/20261126/final30/development`)에서 만든 요건 39(`{notice_id}#G{n}`)·조건 113(`GOLD:…`) |
| 적재 전 | `check_graph_neo4j.py --save data/eval/aura_snapshots/before_gold_v11.json` 정상. `sync_graph_neo4j.py` 읽기 전용 비교: 새 노드 152, 새 관계 166, `Notice.text_requirements` 바뀜 30, 지울 것 0 |
| 적재 | `sync_graph_neo4j.py --apply --confirm-host <호스트>`(지우기 없음, 사용자 승인) |
| 적재 후 1차 | 파일과 같음. V9(개념형 조건인데 ABOUT 없음) 0 → 12로 실패. 업종 7·신청자 유형 2·인증 1·지역 2가 가리킬 개념이 없었다 |
| 보정 | `build.py`가 이 조건에 `about_pending=true`·`about_unmapped`를 적고, V9는 표시 없는 조건만 세며 표시한 조건은 V9b(알려진 값 12)로 센다. 사용자 승인 후 속성 12개 노드만 다시 적용 |
| 적재 후 합계 | 노드 30,678 → 30,830, 관계 57,631 → 57,797. Condition 16,515, Requirement 4,975, ABOUT 22,340 |
| 점검 | 정상. V9 0, V9b 12, V15 1,294 → 1,279(알려진 값 갱신). 기록: `docs/ontology/evidence/check_graph_neo4j_20261128_gold_v11.txt` |
| 판정 영향 | `tools/graphrag/gold_impact.py`: 9,000쌍에서 ELIGIBLE 0, 바뀐 쌍 906(`data/eval/gold_v11_impact.json`). 서비스 판정은 Aura가 아니라 같은 정답 파일을 읽으므로 적재 전부터 반영돼 있었다 |

## 12. 추가 적재: 업종·인증 개념과 검수 조건 ABOUT (2026-11-28, 사용자 결정·팀 검토 전)

| 항목 | 내용 |
|---|---|
| 대상 | 별칭 사전 `data/ref/concept_aliases_v0.1.json`의 새 개념 15개(업종 14: KSIC 대분류 C·M + 공고식 묶음 12, 인증 `기업부설연구소`)와 검수 조건 → 개념 `ABOUT` 46개(기업 유형 24개 조건 포함) |
| 결정 | 업종은 데이터에 나온 값만 개념으로 만든다. 검수 정답의 기업 유형 조건도 개념에 잇는다. 판정 규칙은 바꾸지 않는다(`gold_impact.py` 9,000쌍 결과 동일) |
| 적재 전 | `check_graph_neo4j.py --save data/eval/aura_snapshots/before_concept_aliases.json`. 점검 대상에 `business_type`을 더한 V9는 적재 전 32(예상된 값). 읽기 전용 비교: 새 노드 15, 새 관계 46, 지울 것 0 |
| 적재 | `sync_graph_neo4j.py --apply --prune --drop-extra-props --confirm-host <호스트>`(사용자 승인). 지운 노드·관계 0. 개념에 이어진 조건 8개의 낡은 `about_pending`·`about_unmapped`만 지웠다 |
| 적재 후 합계 | 노드 30,830 → 30,845, 관계 57,797 → 57,843. Concept 370, ABOUT 22,386 |
| 점검 | 정상. V9 32 → 0, V9b 12 → 10(기업 유형 8·신청자 유형 1·지역 1). 기록: `docs/ontology/evidence/check_graph_neo4j_20261128_concept_aliases.txt` |
| 본문 후보 연결 비율 | `tools/graphrag/concept_aliases.py`: 기업 규모 3,660/3,660, 인증 804 연결·일반 단어 2,122 제외·미연결 0(`data/eval/concept_alias_coverage.json`). 본문 후보는 검수 전이라 적재하지 않는다 |


## 13. 사회적경제 개념 이동과 추가 색인 (2026-12-01, 사용자 결정(2026-12-01, 팀 검토 전))

| 항목 | 내용 |
|---|---|
| 대상 | 새 Aura(`473b794e`). 조건추출 결정 시트 1-2 ②에 따라 `CERTIFICATION:사회적기업`·`마을기업`·`자활기업` → `APPLICANT_TYPE:…`(group ORGANIZATION). `tools/graphrag/concepts_laws.py` |
| 적재 전 | `check_graph_neo4j.py --save data/eval/aura_snapshots/before_social_economy_20261201.json` 정상. 읽기 전용 비교: 새 개념 3, 새 관계 8(ABOUT 5·DEFINED_BY 3), 지울 개념 3 |
| 로컬 검증 | `tools/verify_graph_load.py`(로컬 Neo4j 5.26 일회용 컨테이너): S1 첫 적재·S2 멱등·S3 중복 방지·S4 변경 동기화·S5 장애 복구 모두 통과. 노드 31,029·관계 58,268 |
| 적재 | `sync_graph_neo4j.py --apply --prune --prune-labels Concept --confirm-host <호스트>`. 지운 것은 옛 개념 3개와 거기 붙은 관계 8개뿐이다. 같은 비교에 나온 매일 수집 차이(`Notice.fetched_at` 5,149·`is_open` 110 갱신)도 함께 반영됐다 |
| 남겨 둔 것 | 파일에 없는 공고 58개와 그 요건 75·조건 249는 지우지 않았다(`--prune-labels`를 개념으로 좁힘). 지울지는 따로 정한다 |
| 추가 색인 | `schema.cypher`의 `notice_source`·`notice_open`·`concept_scheme`이 Aura에 없었다. 적재 도구가 `CREATE CONSTRAINT`만 읽어 걸었기 때문이다. 이제 `CREATE INDEX`도 읽고, 데이터가 같아도 DB에 없는 제약·색인이 있으면 `--apply`가 건다 |
| 색인 점검 | 색인 15개(유일 제약 10·추가 3·LOOKUP 2) 모두 ONLINE 100%. 노드가 없는 Track·Attachment·Program 제약 3개는 걸지 않는다(그 레이블 노드가 생길 때 건다). EXPLAIN: 공고·개념·조건 ID 조회는 NodeUniqueIndexSeek, scheme 필터·모집 중 공고는 NodeIndexSeek(전에는 NodeByLabelScan) |
| 적재 후 점검 | `check_graph_neo4j.py --compare` 정상, 스냅숏과 바뀐 항목 0. 새 개념은 ABOUT 사회적기업 2·마을기업 2·자활기업 1, 정의 연결 각 1. 옛 `CERTIFICATION` 개념 0. 경고 V15(요건이 없는 공고) 1,279 → 1,389는 적재 전부터 있던 값(매일 수집 차이) |

## 14. 사고: 로컬 적재가 서버의 새 데이터를 덮음 (2026-12-01) — 예방 장치 추가

| 항목 | 내용 |
|---|---|
| 무슨 일 | §13 재적재를 로컬 11-30 그래프 파일로 했다. Aura에는 서버 일일 파이프라인(`deploy/aws/pipeline.sh`, 매일 05:30 KST)이 12-01 수집을 이미 올려 두었다. 그래서 공고 5,149개의 `fetched_at`과 110개의 `is_open`이 하루 전 값으로 돌아갔다 |
| 영향 | 판정·검색은 API 서버의 파일을 읽어 영향 없음. API 그래프 경로(`api/repositories/graph.py`)는 Aura의 `is_open`·`fetched_at`을 쓰므로 공고 110개의 모집 여부가 하루 늦은 값으로 보일 수 있다 |
| 복구 | 다음 서버 일일 실행(12-02 05:30)이 최신 값으로 다시 쓴다. 바로 고치려면 서버에서 `bash deploy/aws/pipeline.sh` 한 번 |
| 예방 | `sync_graph_neo4j.py`가 파일과 DB의 공고 수집일을 비교한다(`older_than_db`). 파일 최신 수집일이 DB보다 앞서고 뒤로 가는 공고가 있으면 `--apply`를 멈춘다(종료 코드 3). 비교만 할 때는 경고. 로컬 Neo4j에서 공고 5개를 12-01로 바꿔 멈춤(3)과 `--allow-older` 통과를 확인했다 |
| 같이 찾은 것 | Aura에만 있는 K-Startup 공고 58개: 45개는 수집 범위(접수 시작일 1년 이내)를 벗어나 원본에서 사라졌는데 보관소(`data/archive/closed/`)로 옮겨지지 않은 마감 공고(보관 단계는 그날 받은 공고만 본다). 13개는 서버가 12-01에 받은 새 공고. 둘 다 지우지 않았다 |
| 보관 수정(같은 날) | 원인: 정리층(`preprocess_notices.carry_closed`)이 이번 수집에 없는 공고를 기업마당만 이어 붙였다. 이제 K-Startup도 이어 붙인다(`closed_reason=OUT_OF_COLLECTION_WINDOW`, 수집 범위 '접수 시작일 1년 이내' 밖). 이미 빠진 45개는 `python -m tools.pipeline.archive data/cleaned/20261130 --backfill-from data/cleaned/20261129`로 로컬 보관소에 넣었다(3,751 → 3,796). 다시 만든 그래프 파일은 이 45개와 요건·조건이 Aura와 같고, Aura에만 있는 것은 서버가 12-01에 받은 새 공고 13개뿐이다 |
| 서버 | 서버 보관소에도 45개가 없을 수 있다. 서버에 11-29 이전 스냅숏이 남아 있으면 같은 `--backfill-from` 명령을 한 번 돌린다. 없으면 다음 수집부터는 새 규칙으로 빠지지 않는다 |

## 15. 사회적경제 개념을 인증으로 되돌림 (2026-12-01) — Aura 반영 대기

| 항목 | 내용 |
|---|---|
| 무엇 | 조건추출 결정 시트 1-2가 ②(기업 형태)에서 ①(인증)로 바뀌어(사용자 결정(2026-12-01, 팀 검토 전)) §13에서 옮긴 개념 3개를 되돌린다. `APPLICANT_TYPE:사회적기업`·`마을기업`·`자활기업` → `CERTIFICATION:…`. `tools/graphrag/concepts_laws.py` |
| 상태 | 코드와 로컬 그래프 파일만 바꿨다. Aura(`473b794e`)는 아직 §13 상태다. 반영은 사용자 승인 뒤 §13과 같은 방법(`tools/sync_graph_neo4j.py --build` 비교 → `--apply --confirm-host 473b794e.databases.neo4j.io`, 옛 개념 3개는 `--prune`)으로 한다. 서버 일일 실행이 파일 날짜를 앞서므로 §14 예방 장치가 멈추면 서버 실행 뒤 다시 만든 파일로 한다 |

## 16. 적재 이력(`first_run`·`last_run`)과 실행분 되돌리기 (2026-12-01) — 로컬 검증, Aura 미적용

수업자료 검토(`docs/reviews/REVIEW_수업자료_적용검토_v0.1.md`) 7번. §14 같은 사고가 나면 그 실행이 만든 것만 골라 지울 수 있게 한다.

| 항목 | 내용 |
|---|---|
| 무엇 | `tools/sync_graph_neo4j.py`가 노드·관계를 쓸 때 `first_run`(처음 만든 실행, `ON CREATE SET`)과 `last_run`(마지막으로 쓴 실행)을 남긴다. 실행 ID는 `--run-id`(기본 지금 시각 `YYYYMMDD_HHMMSS`, KST). 일일 파이프라인(`tools/pipeline/daily.py`, 서버에서는 `deploy/aws/pipeline.sh`가 부른다)은 실행 폴더 이름(`data/pipeline/runs/<이름>`)을 넘긴다. 실행 폴더의 `aura_plan.json`에도 `run_id`가 남는다 |
| 비교에서 뺌 | 두 속성은 그래프 파일에 없고 DB에만 있다. 비교(`diff_graph`)에서 "바뀐 속성"·"DB에만 있는 속성"으로 세지 않으므로 이력만 다르면 "같음"이고 쓰지 않는다. 그래서 `last_run`은 실제로 쓴(만들거나 값이 바뀐) 것만 바뀐다. `--drop-extra-props`(`SET n = 속성`)에서도 `first_run`은 지키고 `last_run`만 새로 쓴다. 공고 수집일 검사(`older_than_db`)·제약 확인(`missing_schema`)과는 관계없다(색인은 추가하지 않았다) |
| 조회 | `python tools/sync_graph_neo4j.py --new-since <실행 ID>`: `first_run`이 그 실행 ID 이상인 노드·관계를 레이블·실행별로 센다(읽기 전용, 그래프 파일을 읽지 않음). 실행 ID는 문자열로 비교하므로 같은 형식(`YYYYMMDD_HHMMSS`)끼리 시간 순이다 |
| 되돌리기 | `python tools/sync_graph_neo4j.py --rollback-run <실행 ID>`: 기본은 건수만 본다. `--apply --confirm-host <호스트>`일 때 ① `first_run`이 그 실행인 관계를 모두 지우고 ② `first_run`이 그 실행이면서 남은 관계가 없는 노드를 지운다(1,000개씩). 다른 실행이 붙인 관계가 남은 노드와 사람이 검수한 노드는 남긴다. 지울 합계가 `--max-delete`를 넘으면 종료 코드 3 |
| 되돌리지 못하는 것 | 그 실행이 값만 바꾼 노드(`last_run`만 그 실행)와 `--prune`으로 지운 것은 옛 값이 없다. 계획 출력에 "속성만 바꾼 노드" 건수로 알린다. 이전 그래프 파일로 다시 `--apply`해 맞춘다. 이력 도입 전에 올린 노드·관계(지금 Aura 전부)는 `first_run`이 없어 어떤 실행으로도 지워지지 않는다 |
| 로컬 검증 | Docker `jiwongak-neo4j-verify`(Neo4j 5.26, `bolt://localhost:17687`). `tools/verify_graph_load.py`에 S6을 더해 S1~S6 모두 통과(노드 31,334·관계 58,897). S6: ① 첫 적재(`verify_r1`)는 모든 노드·관계가 `first_run=last_run=verify_r1` ② 조건 하나를 바꾸고 하나를 지운 둘째 실행(`verify_r2`, 쓴 행 2)은 바뀐 조건만 `first_run=verify_r1, last_run=verify_r2`, 새로 만든 것 0 ③ `verify_r2` 되돌리기는 "지울 것이 없다"(종료 0) ④ 요건 하나(조건 1, 관계 3)를 더한 셋째 실행(`verify_r3`) 뒤 노드 +2·관계 +3. 되돌리기 계획(읽기 전용)은 DB를 바꾸지 않고, `--max-delete 1`이면 종료 코드 3, `--apply`로 되돌리면 그 요건·조건만 사라지고 건수가 셋째 실행 전과 같다 ⑤ 원래 파일로 다시 맞추면 첫 적재 건수와 같다. 따로 `--drop-extra-props`(`verify_r5`)로 조건 하나의 값·여분 속성을 고쳤을 때 `first_run=verify_r1`이 남고 `last_run=verify_r5`가 됐다 |
| 시험 | `python -m unittest tools.test_sync_graph`(새 묶음 `RunHistoryTests` 5개: 이력은 비교에서 빠짐, 쓰기 문장의 `ON CREATE SET`·`last_run`, `--drop-extra-props`의 `first_run` 유지, 되돌리기 문장·계획 건수, 실행 ID 형식·옵션 충돌) |
| Aura 반영 | 아직 하지 않았다. 코드가 병합되면 다음 서버 일일 실행부터 새로 쓰는 것에 이력이 붙는다(이력만으로는 아무것도 쓰지 않으므로 병합 자체로 Aura가 바뀌지 않는다). 손으로 올릴 때는 §2 절차대로 비교한 뒤 `python tools/sync_graph_neo4j.py --apply --with-rules --run-id <YYYYMMDD_HHMMSS> --confirm-host 473b794e.databases.neo4j.io`. 어떤 실행을 되돌릴 때는 `python tools/sync_graph_neo4j.py --rollback-run <실행 ID>`로 건수를 보고 승인 뒤 같은 명령에 `--apply --confirm-host 473b794e.databases.neo4j.io` |
