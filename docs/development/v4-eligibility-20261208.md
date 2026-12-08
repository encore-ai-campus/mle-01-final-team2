# 2026-12-08 v4 eligibility 작업 보존

상태: **1-5 통합 구현 완료, 최종 안전성 보완 대기**.

1-4A~1-5의 검증된 로컬 작업을 별도 feature 브랜치에 보존한다. 공식 Gold 확정, 운영 적용 완료 또는 최종 성능 평가 완료를 의미하지 않는다. 운영 API에는 v4 공고 실행기를 연결하지 않았다. R2/R7 팀 합의 대기, N02/N08 HOLD, N17-C05 보류 및 SOURCE_INSUFFICIENT 23건은 유지한다.

## 검증 시점의 결과

- 실제 공고 20건, 합성 프로필 시나리오 85건: 모두 NEEDS_CHECK.
- 서버 binding 19개, 평가기 호출 고유 조건 35개, SAT/UNSAT 재현 조건 26개.
- 기존 루트 참조 254개, 개발 차단 187개 중 원자 실행 기능 기준 17개 해소·170개 잔여. 신규 문맥 차단 ID 1개.
- 관련 회귀 250 passed 및 61 subtests passed.
- 전체 `.venv\Scripts\python.exe -m pytest -q`: 1,873 passed, 36 skipped, 1 failed, 446 subtests passed.
- 기존 실패: `tools/test_silver_v2_and_synthetic.py::WriteSftTests::test_default_file_unchanged_and_extra_appended`의 LF/CRLF 바이트 비교. 신규 실패 0건.
- 보호 파일 2,810개 전후 SHA-256 일치. 커밋 준비 시 원본 해시를 추가 확인한다.

## 자료 및 재현

소스와 테스트, 작은 개발 보고서·요약 검증 결과·재현 스크립트만 개별 경로로 커밋한다. `.gitignore`의 `outputs/` 제외 정책은 유지하고 이번에 선별한 텍스트 개발 자료에만 명시적인 `git add -f -- <file>` 예외를 사용한다. 대용량 실행 기록·원문 인용·개인 검수 엑셀·원본 데이터 및 상세 보호 해시 목록은 로컬에 보존한다.

격리된 통합 실행 재현 명령:

```powershell
.venv\Scripts\python.exe outputs/v4_notice_integration_20261208/run_integration.py
```

이 명령과 실제 후보 테스트는 별도로 확보한 로컬 입력 스냅샷을 필요로 한다. 해당 입력을 이 커밋에 포함하지 않으므로 새 checkout만으로 실제 공고 테스트를 재현할 수는 없다. 입력 위치는 실행 스크립트와 개발 보고서에 기록되어 있다. 원본을 Git에 추가해 이 의존성을 우회하지 않는다.

이 브랜치는 당시 로컬 main `846109bf8ce6aca84c390698047fd35c4f885acd`에서 분기한다. 커밋 준비 시 원격 main은 9개 커밋 앞서 있었으며 pull/merge/rebase 없이 현재 작업 상태를 보존한다. 다음 작업은 이 feature 브랜치에서 1-5 최종 안전성 보완부터 재개한다.
