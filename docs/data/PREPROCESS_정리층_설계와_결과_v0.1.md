# 정리 층(전처리) 설계와 결과 (v0.1)

> 2팀 · 2026-11-24 · 대상: 기업마당 1,294건, K-Startup 3,822건(접수 시작일 기준 최근 1년 3,819건 + 모집 중 3건)
> 수치는 `tools/preprocess_notices.py`를 실행해 센 값이다. 정리 결과는 **로컬 전용**(`data/cleaned/`, Git 제외)이다.

## 1. 결론

- 두 포털의 원본에서 **공통 스키마의 정리 층을 만들었다**: 공고 5,116건, 검색 청크 32,930개.
- 정리는 **되돌릴 수 있는 것만** 했다(줄바꿈·HTML 엔티티·공백, 필드 이름·ID, 기관명 분리, 날짜 형식, 상태). 나이·업력·업종 값의 정규화와 요건 승인은 하지 않았다(골든셋 뒤).
- K-Startup은 동료 정리본이 아니라 **원본에서 다시 정리**했고, 정리본과 원본의 텍스트·URL이 공백·엔티티 차이를 빼고 같은지 30,576개 필드로 검사해 **불일치 0**이다.

## 2. 입력과 규칙

| 항목 | 내용 |
|---|---|
| 기업마당 | `data/bizinfo/parsed/20261124_091601`(파싱 결과) + 로컬 첨부 추출 텍스트. 제목은 API 원본(`pblancNm`)을 `title_raw`로 보존 |
| K-Startup | `data/kstartup/raw/20261124_full`(전체 30,632건을 받은 원본)에서 접수 시작일 2025-11-24 이후 3,819건 + **모집 중이면 시작일과 무관하게 포함**(3건 추가) |
| 멱등성 | 같은 입력이면 같은 결과. 입력은 건드리지 않고 새 폴더에만 쓴다 |
| 연락처 | 공공기관 연락처는 가리지 않는다(팀 결정). `[REDACTED…]` 대체 문자열 0건 |
| 첨부 | 기업마당 본문출력파일의 자격·제외·기준·혜택·기간·방법 구간만 청크로 만든다. K-Startup은 API에 첨부 칸이 없고 `robots.txt`가 경로를 금지해 없음 |

### 정리 규칙과 하지 않은 것

| 구분 | 한 것 | 하지 않은 것 |
|---|---|---|
| 텍스트 | CRLF→LF, HTML 엔티티 해제(`&amp;`→`&`), NBSP·0폭 문자 제거, 줄 끝 공백 제거, 3줄 이상 빈 줄 축소 | 문장 수정, 요약, 번역, 오타 교정 |
| ID·버전 | `notice_id`(`BIZINFO:…`·`KSTARTUP:{pbanc_sn}`), `fetched_at`, `version`, `is_latest`, `content_hash`, `raw_hash` | |
| 날짜·상태 | `YYYYMMDD`→ISO, 마감 `23:59:59+09:00`, `period_status`(마감 있는 모집 중 / 날짜 없는 모집 중 / 종료) | 날짜 없는 공고를 임의로 마감 처리 |
| 기관 | K-Startup 기관 문자열을 쉼표로 나눠 `org_names`, 끝 단어가 직함이면 `org_role_titles`로 분리, 원문은 `org_raw` | 기관 동일성 판단(`SAME_AS_CANDIDATE`) |
| 지역 | K-Startup 약칭→코드 사전, 기업마당은 소관 기관이 시도일 때만 코드. 해시태그는 `region_tags_hint`로만 보존 | 해시태그를 지역 근거로 사용 |
| 구조화 값 | `business_age_raw`, `founder_age_raw`, `applicant_target_raw` 원문 문자열 보존 | 숫자 조건으로 확정, 옵션 관계(AND/OR) 결정 |
| 재공고·연장 | 제목·기관이 비슷한 공고 묶음 **후보 ID**(`related_group_id`)와 신호(연장·재공고) | `SUPERSEDES` 확정 |
| 첨부 URL | 형식이 깨진 안내 URL에 `guide_url_malformed` 표시 | URL 수정 |

## 3. 결과

| 항목 | 값 |
|---|---|
| 공고 | 5,116건(기업마당 1,294, K-Startup 3,822). 모집 중 기업마당 1,294·K-Startup 158 |
| 검색 청크 | 32,930개. 기업마당 API 요약·자격·접수 방법 3,546 + 첨부 구간 12,288, K-Startup 17,096. 길이 최소·중앙·95%·최대 [20, 120, 873, 899] |
| 청크 품질 | 20자 미만 청크 0, ID 중복 0, 공고 없는 청크 0, 대체 문자열 청크 0 |
| 텍스트 검사 | CR 문자 0, HTML 엔티티 0, `[REDACTED…]` 0 |
| 날짜 검사 | 시작일>마감일 0, 모집 중인데 마감 지남 0 |
| 원본 충실도 | K-Startup 30,576개 필드(텍스트·URL) 중 공백·엔티티 차이를 제외한 불일치 **0** |
| 정리로 바뀐 필드(공고 수) | K-Startup 제목 382, 자격 문구 2,202, 본문 1,724, 지원 내용 2,533, 평가 2,761, 분야명 52 / 기업마당 제목 20(바뀐 것은 대부분 줄바꿈·공백·엔티티) |
| 기관 정리 후보 | K-Startup 151건에 표시(직함 분리 106, 복수 기관 50). 검토용 `org_split_review.csv` |
| 재공고·연장 후보 묶음 | 412개 묶음, 1,062건. 그중 제목에 연장·재공고 신호가 있는 것 111건. 검토용 `related_groups.csv` |
| 형식이 깨진 안내 URL | 2건(예: `http://http//…`) 표시만 하고 수정하지 않음 |

### 연결 확인
`tools/graphrag/`의 엔진이 이 정리 층을 읽도록 연결했다(`Engine()`은 `data/cleaned`가 있으면 그것을 쓴다). 단위 시험(graphrag 21개, 전처리 11개)이 통과했고, SQL 베이스라인 비교는 300개 프로필·모집 중 1,452건에서 불일치 0이다.

## 4. 20건 눈 확인(무작위, 두 포털 10건씩)과 발견한 점
- 날짜·기관·지역 코드·모집 상태가 원문과 맞았다.
- **기업마당 지역:** 소관 기관이 중앙부처인 공고는 제목에 `[경북]`, `[울산]`이 있어도 지역 코드가 비어 있다(10건 중 4건, 전체 330건). 제목 접두를 근거로 쓸지는 별도 결정이 필요하다(`[광주]` 공고의 광주/전남 구분과 같은 문제).
- **기업마당 마감일:** 날짜가 있는 공고는 일부이고 나머지는 `OPEN_NO_DATE_DEADLINE`이다.
- 눈으로 본 표본이 작아 이 점검은 정확도 지표가 아니다.

## 5. 한계
- 기관 직함 분리는 "마지막 단어가 직함으로 끝나면" 규칙이라 `생명공학창업보육센터장`처럼 부서명이 붙은 경우 부서명이 직함으로 분류된다. 검토 CSV로 확인해야 한다.
- 재공고·연장 묶음은 제목 유사도 후보이며 틀린 묶음(같은 기관의 다른 사업)이 섞일 수 있다.
- K-Startup 본문 요건은 API 문구뿐이다(제외 요건 필드 비어 있음, 첨부 없음).
- 기업마당 일반 첨부 1,360개는 아직 받지 않아 청크에 없다.
- 지역 값을 가져온 원천 필드는 `region_source`(`supt_regin`·`jurisdiction_org_sido`·없음)다. 2026-11-25에 `region_basis`에서 이름을 바꿨다(설계서의 `region_basis`는 판단 기준을 뜻한다).
- 정리 층은 정규화 확정값을 담지 않는다. 지역·업력·연령 조건은 `tools/graphrag/cleaned.py`가 원문 문자열에서 읽는다.
- 기준일(`TODAY = "2026-11-24"`)이 코드에 고정되어 다시 돌리면 같은 폴더를 덮어쓰고, 앞 스냅숏과의 차이(새로 생김·바뀜·마감·사라짐)를 계산하지 않는다. 재수집 설계는 `docs/architecture/DESIGN_신규데이터_파이프라인과_상위법령_v0.1.md` §3(단계 3 정리층·단계 4 차이 계산)에 있다.

## 6. 실행

```powershell
python tools/preprocess_notices.py          # data/cleaned/<날짜>/ 생성
python tools/test_preprocess.py             # 단위 시험 11개
python tools/test_graphrag.py               # 평가기 시험 21개(정리 층 연결 후에도 통과)
```

| 산출물 | 위치 |
|---|---|
| 공고 | `data/cleaned/<날짜>/notices.jsonl` |
| 청크 | `data/cleaned/<날짜>/chunks.jsonl` |
| 검증 리포트 | `data/cleaned/<날짜>/cleaning_report.json` |
| 기관·묶음 검토 목록 | `data/cleaned/<날짜>/org_split_review.csv`, `related_groups.csv` |

## 7. 다시 수집(2026-11-29)

순서(저장소 루트):

```powershell
python tools/collect_bizinfo.py                     # data/bizinfo/raw/<날짜_시각>/, raw/LATEST 갱신
python tools/parse_bizinfo.py --prev data/bizinfo/parsed/<이전 run>/notices.jsonl
python tools/collect_kstartup_full.py               # data/kstartup/raw/<날짜>_full/ (로컬 전용)
python tools/download_bizinfo_attachments.py --resume data/bizinfo/files/<기존 폴더> --notice <새 공고 ID> ...
python tools/extract_attachment_text.py --files data/bizinfo/files/<기존 폴더> --ocr --incremental --workers 4
python tools/preprocess_notices.py --carry-closed-from <이전 정리층 날짜>
python -m agent.rag.build_index                     # 바뀐 청크만 다시 임베딩
python tools/graphrag/build.py export               # Aura 적재는 별도 승인
```

- **기준일**: `preprocess_notices.py`와 판정 엔진(`tools/graphrag/engine.py`의 `TODAY`)은 이제 고정값이 아니라 데이터 날짜를 쓴다. 정리층은 기업마당 `raw/LATEST` 수집 날짜, 엔진은 `data/cleaned/LATEST` 날짜다. 같은 데이터면 같은 판정이다.
- **마감 공고 이어 두기**(사용자 결정 2026-11-29, 팀 검토 전): 기업마당 API는 마감 안 된 공고만 준다. 이전 정리층에 있었는데 이번에 없는 기업마당 공고는 지우지 않고 `is_open=false`, `period_status=CLOSED`, `closed_reason=NOT_IN_CURRENT_API`, `closed_detected_at`으로 이어 둔다(청크도 함께). 개발용 정답 30건 중 2건(125974, 126490)이 이번에 마감되어, 이어 두지 않으면 서비스·그래프에서 빠진다. 보고서의 `carried_closed`에 출처와 개수가 남는다.
- **첨부 증분 추출**: `--incremental`은 보고서에 없는 파일만 읽어 더한다. 기존 OCR 결과를 다시 만들지 않는다.

2026-11-29 결과(`data/cleaned/20261129`):

| | 2026-11-24 | 2026-11-29 |
|---|---|---|
| 공고 | 5,116 (기업마당 1,294 · K-Startup 3,822) | 5,259 (기업마당 1,381 · K-Startup 3,878) |
| 모집 중 | 1,452 (1,294 · 158) | 1,473 (1,296 · 177) |
| 기업마당 새 공고 / 마감되어 이어 둔 공고 | | 87 / 85 |
| 첨부 추출 | 1,294 파일 | 1,381 파일(새 87: OK 82 · OCR 5) |
| 청크 | 32,947 | 34,311 |
| 개발용 정답 공고(모집 중) | 30 (16) | 30 (14), 판정 변화 0 |

- 시험 460개 통과, 파일럿 판정 일치율 0.633으로 같다. Aura는 아직 2026-11-24 그래프다(2026-11-30 Aura 계정 이전 때 다시 적재).
