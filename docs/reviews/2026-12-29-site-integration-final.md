# 2026-12-29 사이트 개선 최종 통합 보고서

## 통합 상태

- 작업 브랜치: `codex/20261229-submitted-alerts`
- 통합 기준: `origin/main` `16fad4d201e46b6657a9cd1d84e6d23708f66a22`
- Latest origin/main updates PR #595 and #597: documentation and evaluation materials only; no runtime code changes.
- 사이트 개선 변경사항 체크포인트: `47fabf18f33a2eb37dc3fb09286e6b2b64e0488f`
- 통합 커밋: `b7340ed` 및 최신 문서 커밋 반영 병합 `fc63cfd`; final latest-main merge: `d0a3234`
- 푸시, PR, 운영 배포는 수행하지 않았다.
- v4 테스트 수정 worktree와 다른 브랜치는 수정하지 않았다.

최신 main에 있던 알림 정책, 캘린더 페이지, 필수 서류 보유 상태, 메일 유입 저장, 문서 체크리스트 및 API 계약을 보존하면서 사이트 개선 변경을 통합했다. 작업 과정에서 확인한 코드 충돌은 의미를 비교해 조정했고, 테스트나 검증 조건을 완화하지 않았다.

## 기능 통합 결과

- 알림: FILED 기반 마감 알림 제외, 저장 공고 전체의 NEW_NOTICE 중복 제외, 포털 간 중복 제거, 추천 순위, 서류 갱신 알림, 실패 기록·재시도와 사용자별 오류 격리를 유지했다. `stage` 조회가 실패하면 마감 알림은 차단하고, stage 없는 안전 조회로 기존 관심 공고 ID를 얻어 새 공고 중복 발송도 차단한다.
- 관심 공고 API 및 화면: `apply_url`과 `detail_url`을 기존 메타데이터 조회에 추가했다. localStorage의 기존 데이터와 호환되며, 유효한 외부 신청 링크, 완료 단계의 알림 제외 표시, 선정 결과 일정 연결을 유지했다. main의 별도 캘린더 페이지와 로그인 전 저장 요청도 보존했다.
- 공고 상세: main의 메일 유입 저장, 캘린더, 서류 체크 기능과 개선된 한눈에 보기 요약을 결합했다. 목적, 지원 내용·규모, 자부담, 자격, 접수 기간, 신청 방법·준비사항 및 선정 결과 발표 일정에 원문 근거를 연결한다.
- 추출 안전성: 첨부 원문 미확보와 원문 미기재를 구분하고, 불명확한 금액·복수 일정·복합 자격 조건을 확정 정보처럼 만들지 않는다. 기존 `support_amount_max` 정렬 및 판정 로직은 변경하지 않았다.
- OpenAPI 산출물은 SavedNotice 응답 계약에 맞게 갱신했다. 최종 main의 후속 문서 커밋은 문서 변경만 포함했다.

## 검증 결과

통합된 코드와 API 산출물 갱신 후 수행한 검증 결과:

- Full Python pytest: **3,720 passed, 140 skipped, 0 failed** (about 412 s; 1,672 warnings). Detailed per-skip breakdown was not retained in the existing log. Source-level known skip conditions include missing local-only data (`tests/local_data.py`) and missing bash (`tests/test_prune_images.py`); these do not account for all 140 with available records.
- 알림 API 및 발송 집중 테스트: **58 passed**
- TypeScript 타입 검사: 통과
- 전체 Vitest: **38개 파일, 258개 테스트 통과**
- Next.js 프로덕션 빌드: 통과
- 변경 Python 파일 py_compile: 통과
- `git diff --check`: 통과 (Git의 LF/CRLF 변환 안내만 출력)
- Ruff on changed Python files: **48 findings**. Against the same files at latest `origin/main`, baseline is 48 and **new findings: 0**.

- `tools/export_contracts.py --check` passed after the latest-main merge. Deployment-environment notices were printed, but the contract check exited successfully.

실제 표본 비교에서 확인한 대표 사례에는 K-Startup의 “평가 후 3일 이내”, `12.28`, `2026.12.2`, 기업마당의 개별 통보 방식, 첨부 원문 미확보, 복수 근거로 인한 확인 필요가 포함됐다. 이 표본은 원문 대비 동작 점검 자료이며 전체 공고의 정확도나 사람 검수된 정답으로 간주하지 않는다.

## 화면 및 운영 검증 한계

- 로컬 Next 서버에서 `/saved` HTTP 200은 확인했다. 브라우저 화면 캡처 검증은 Playwright 브라우저 바이너리 부재와 브라우저 자동화 호스트 접근 불가로 완료하지 못했다. 별도 브라우저나 대용량 의존성은 설치하지 않았다.
- 실제 이메일 발송, 운영 DB 변경, 운영 배포 및 운영 서비스 검증은 하지 않았다.
- Current C: free space at final check: **about 6.94 GiB** (7,450,587,136 bytes).

## 운영 적용 전 확인 및 잔여 과제

1. 발송 계획 생성 후 실제 발송 전까지 신청 단계가 바뀌는 동시성 한계가 있다. 발송 시점 재검증은 후속 설계·작업으로 남긴다.
2. 공고 원문 또는 첨부가 수집·추출되지 않은 경우 한눈에 보기의 정보 범위가 제한된다. 사용자에게 확인 상태와 이용 가능한 근거를 보여준다.
3. 선정 결과 발표 일정은 공고 미기재·모호한 표현·일정 변경 가능성이 있어 확정이나 실제 발표 보장으로 표시하지 않는다.
4. 사업자등록번호 기반 기업 정보 조회는 외부 제공 권한과 허용 정보 범위를 확인하지 않아 구현하지 않았다.
5. 운영 환경에서 DB stage 컬럼 및 실제 알림·인증·외부 링크 동작을 검증해야 한다.
6. 모바일과 데스크톱 실제 브라우저 렌더링 검증은 완료되지 않았다.
