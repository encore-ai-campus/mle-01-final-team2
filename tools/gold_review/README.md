# Gold Set 검수 배포 안내

## 파일 받기

1. Git에서 최신 `tools/gold_review` 코드와 안내를 받습니다.
2. 내부 공유 채널에서 `gold_review_reviewers_offline_kit_20261209.zip`을 받아 저장소 루트에 압축 해제합니다. 경로를 그대로 유지하세요. 공고 검수 데이터와 원문·첨부가 포함되어 Git이나 공개 채널에 올리지 않습니다.
3. 팀원 C는 보안 전달된 `gold_review_coordinator_offline_kit_20261209.zip`도 저장소 루트에 압축 해제합니다. manifest 검증에 필요한 과거 Gold·평가 기준 파일이 포함되므로 C만 보관합니다.
4. `tools/gold_review/offline_kit_manifest.json`과 작업 CSV의 manifest 버전·해시를 확인합니다.

## A/B 독립 검수

1. 검수자마다 별도 Chrome 사용자 프로필을 사용합니다. Chrome에서 `tools/gold_review/review_interface.html`을 엽니다.
2. 검수자 ID `REVIEWER_A` 또는 `REVIEWER_B`를 입력하고 본인의 `reviewer_A_tasks.csv` 또는 `reviewer_B_tasks.csv`만 확인합니다. 공고·단계·대상 ID를 화면과 대조합니다.
3. 요구 검수 인원이 2명인 대상은 A와 B 모두 독립 검수합니다. 1명 대상은 작업량을 맞춰 A 또는 B 한 명에게 배정했습니다. 본인 배정 대상만 검수하고 다른 검수자의 판단을 먼저 보지 않습니다.
4. 공식 원문과 정규화 내용을 확인하고 `일치`, `수정 필요`, `확인 필요`, `보류` 중 판단을 기록합니다. 근거나 의미가 불명확하면 승인하지 말고 확인 필요 또는 보류로 남깁니다. 직접 비교 체크와 판단별 입력 요건은 화면과 `human_review_guide.md`를 따릅니다.
5. 임시 저장은 현재 Chrome 프로필에만 저장됩니다. 같은 컴퓨터·프로필·파일 경로에서 이어서 작업하세요. 작업을 마치면 JSON을 내보내 내부 지정 제출 채널로 C에게 전달합니다. JSON을 직접 수정하거나 A/B 결과를 합치지 않습니다.

## C 병합 및 불일치 조정

C는 독립 자격 검수를 하지 않습니다. A/B JSON을 병합하고 검수기·manifest를 확인하며, 실제 불일치가 생긴 대상만 조정합니다. 현재 검수 이벤트가 없으므로 `reviewer_C_tasks.csv`는 비어 있습니다. 실제 병합 후 생성되는 `review_conflicts.csv`와 `review_conflicts.html`에서 C의 조정 대상을 확인합니다.

저장소 루트에서 실행합니다. Python 3.11 이상과 Node.js가 필요하며 추가 Python 패키지는 없습니다.

```powershell
node tools/gold_review/review_export_validator.js reviewer_A.json
node tools/gold_review/review_export_validator.js reviewer_B.json
.venv/Scripts/python.exe tools/gold_review/merge_review_results.py reviewer_A.json reviewer_B.json
```

격리 입력, manifest 불일치, 단독 검수, 불일치, 근거 부족 및 정책 대기를 확인합니다. 불일치 조정자는 C이며 A/B와 구분되어야 합니다. 원문 근거를 기록하고 조정 JSON을 별도 내보낸 뒤 다시 병합합니다.

```powershell
.venv/Scripts/python.exe tools/gold_review/merge_review_results.py reviewer_A.json reviewer_B.json --adjudications review_adjudications.json
```

병합기는 저장소 루트의 `outputs/gold_human_review_20261209/`에서 manifest·패킷을, `outputs/official_source_comparison_20261209/`에서 비교자료를 읽습니다. 두 오프라인 키트를 저장소 루트에 압축 해제해 상대경로를 유지하세요. 오프라인 원문 파일은 `outputs/official_source_comparison_20261209/source_inventory.jsonl`에서 공고 ID와 `raw_file`을 대조해 찾습니다.

## 고정 정책 및 데이터 보호

공식 원문 1명, 일반 원자 조건 1명, 검수 전에 고정된 중요·불명확 원자 조건 2명, 복합 논리 2명, 프로필 기대 판정 2명, 공고 완전성 2명 정책을 유지합니다. 중요 조건 194개의 범위 해시는 `9add538de6ef16ae059492cd9b4050d544e9a2f307445dda622da78f57a5d2c8`입니다.

772개 고유 대상의 독립 검수 배정은 총 1,217건입니다. A/B는 각각 609건과 608건입니다. C의 조정 역할은 실제 불일치에 한정되며 현재 조정 대상은 없습니다. 단독 검수와 다수 검수 합의는 구분되고, 인원 충족이나 일치만으로 공식 Gold가 승인되지 않습니다.

검수 HTML, 원문·첨부·추출 텍스트, 배정 CSV 및 사람 검수 JSON은 오프라인 전용입니다. 기존 Gold·평가 자료는 검증 기준선으로만 읽고 수정하지 않습니다. 운영 API 연결은 하지 않습니다.
