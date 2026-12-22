# 조건 추출 평가 데이터 점검 · 2026-12-08

## Oracle 부분 일치

정책 1.2.0의 SFT 평가 경로는 예측을 정규화했지만, 같은 정책의 `evaluate_conditions_v12.evaluate_detail`과 달리 지역 개념 정규화를 적용하지 않았다. `BIZINFO:PBLN_000000000118927`의 정답은 `강원특별자치도`, 기존 SFT 답은 `강원도`여서 같은 지역을 다른 값으로 채점했다. 근거 span은 정확히 일치했다.

`sft_eval_model.run`의 정책 1.2.0 경로에서 정답과 예측 양쪽에 기존 `region_canon`을 적용했다. 바뀐 정책이나 임의의 oracle 예외는 없으며, 정책 1.1.0 경로는 그대로다. 기존 SFT 시험셋 oracle과 최신 정답으로 재생성한 시험셋 oracle 모두 엄격 F1 1.0이다. 일반 모델 예측의 평가에도 같은 변경이 적용되므로 과거 결과와 직접 비교하려면 같은 버전의 평가기로 다시 실행해야 한다.

## 데이터 버전 차이

`data/sft/conditions_v2/manifest.json`은 정답 파일 SHA-256 `62c42dd07d0eee143cd31c78d43e9b10d75ab39e1cd503e84515162d024c475c`를 기록하고 있다. 현재 동일 경로의 정답 파일 해시는 `01024d20e58f02e83610eb2a843468d977c4e2850cbd07a4ca9821b02cd1ca83`다. 기존 v2를 덮어쓰지 않고 현재 정답에서 `data/sft/conditions_v2_rebased_20261208`을 새로 만들었다. 테스트 6건·학습 24건의 기본 정답 데이터와 교차검증 분할이며 기존 은 라벨·합성 학습 묶음은 새 디렉터리에 포함하지 않았다. 새 manifest는 현재 정답 해시를 기록하고 오염 점검을 통과했다.

기존 SFT 데이터와 선택된 정답의 해시가 다르면 SFT 평가 요약에 `SFT_GOLD_HASH_MISMATCH`를 기록하고, 비교 도구의 JSON 행과 Markdown에도 사전 점검 경고를 전달한다. 모델 실행은 이 변경만으로 차단하지 않는다. 기존 v2를 쓰는 평가와 새 데이터 묶음의 결과는 구분해 기록해야 한다.

## 원본 스냅샷 해시: 미해결

v1.1 정답 manifest가 기록한 스냅샷 SHA-256은 `2cbcf09df66f8ba2c2c906451b228dad18ef0b562ed4ac9ad7e2d4042cc5a901`이다. 현재 `data/normalized/v1/20261125_g2b/notices.jsonl`의 해시는 `6e10fac59b127e8346b107c599e8890dd98c607f7ddf50a582dcb3daef775939`이며 현재 Git LFS 포인터와는 일치한다. 기존 manifest에 기록된 원본은 로컬 Git LFS 캐시에서 찾지 못했다. 원본이 언제 왜 달라졌는지와 전체 파일 내용의 동등성은 확인하지 못했다.

현재 스냅샷에서 v1.1 개발 정답 공고 30건의 주 원문 30건과 확인 가능한 제목 보조 근거 2건은 일치했다(점검 결과(`data/eval/sft_snapshot_provenance_audit_20261208.json`, 로컬 보관)). 이는 **전체 원본이 동일하다는 증명은 아니다.** 원본 스냅샷 확보 또는 별도 승인된 새 데이터 계보 수립 전까지 `INPUT_HASH_MISMATCH:normalized_snapshot` 경고를 유지한다. 기존 manifest의 해시나 원본 파일을 임의로 교체하지 않았다.

## 검증

- 새 데이터 묶음 oracle 결과(`data/eval/sft_oracle_test_p120_20261208_rebased.json`, 로컬 보관): 23/23 일치, 엄격 F1 1.0. 전체 스냅샷 해시 경고는 계속 존재한다.
- `tools.test_sft_dataset`, `tools.test_sft_compare_models`, `tools.test_sft_structured_output`: 23건, 성공 21·의존성 미설치로 건너뜀 2.
- 전체 `python -m unittest discover -s tools -p 'test_*.py'`: 437건, 실패 1·오류 2·건너뜀 6. `test_eval_guard`는 `langgraph`, `test_measure_supabase_latency.MeasureTests.test_verify_local`은 `jwt` 미설치로 오류가 났다. `test_silver_v2_and_synthetic.WriteSftTests.test_default_file_unchanged_and_extra_appended`는 CRLF와 LF 바이트 차이로 실패했다. 이 세 건은 별도 원인 확인 및 재검증이 필요하다.
- 모델별 과거 결과는 수정 전 채점 경로와 이전 SFT 데이터를 사용했고 모델 응답 원문이 보존되지 않아 재채점할 수 없다. 새 데이터와 수정된 평가기로 새로 측정해야 한다.
