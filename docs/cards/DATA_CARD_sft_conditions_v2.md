# 데이터 카드: 조건 추출 SFT 데이터 v2 (`data/sft/conditions_v2`, 형식 `sft-conditions-1`)

- 작성: 2026-11-30 · 상태: **사용자 결정(2026-11-29, 팀 검토 전)**. 정답 v1.2 정규화·은 라벨 사용은 팀 검토에서 바뀔 수 있다. 바뀌면 아래 §8대로 다시 만든다
- 앞 버전: `docs/cards/DATA_CARD_sft_conditions_v1.md`(정답 v1.1). 목적·형식·시험 공고는 같고, **정답 표기 관례와 은 라벨 묶음**이 다르다
- 결정 근거: `docs/condition/DECISIONS_조건정답_v1.2_정책1.2.0_v0.1.md`(D1~D9) · 학습 안내 `docs/guides/GUIDE_Qwen_QLoRA_학습_v0.1.md`

## 1. 목적

v1과 같다. 공고의 **신청 자격 문장 → 조건 JSON** 추출기를 QLoRA로 미세조정하고, 같은 시험 6건에서 `base`·`fields`·`qlora`를 비교한다(기초 설계 §6.1·§6.5).

- 모델은 판정하지 않는다. 판정은 규칙 평가기가 한다
- 쓰면 안 되는 곳: 모델 출력만으로 자격을 판정하는 용도, 공고 원문 재배포
- v2를 쓰는 채점은 **평가 정책 1.2.0**(정답 v1.2와 비교, 예측에도 같은 정규화 뒤 엄격 일치)이다. `sft_compare_models.py`는 기본이 1.2.0·v2이고, `sft_eval_model.py`는 `--policy 1.2.0 --sft-dir data/sft/conditions_v2`를 붙인다

## 2. 출처

| 항목 | 값 |
|---|---|
| 정답 | `data/goldsets/conditions/v1.2/20261129/final30/development/reviewed_condition_gold.jsonl`(공고 30, 조건 116, SHA-256 `62c42dd0…4c475c`) |
| 정답 v1.2 만든 법 | 정답 v1.1(팀 검수 116조건)에 정규화만 적용(`tools/build_gold_v12.py`). 조건 ID·원문 위치는 v1.1과 같고 옛 필드는 `field_v11`·`category_v11`에 남김 |
| 은 라벨 | `data/goldsets/conditions/expansion_v1/silver_labels.jsonl`(공고 24, 조건 108, `review_status: SILVER_AI_ADJUDICATED`) |
| 원문 | 기업마당·K-Startup 공고 API의 자격 필드. 첨부(HWP/PDF) 본문은 없다 |
| 원문 수집 | 2026-11-25 스냅숏(은 라벨 공고는 `data/condition_inputs/v1/20261125/extraction_inputs.jsonl`에서 고름) |

- 해시는 git에 든 LF 줄바꿈 파일 기준이다. Windows에서 `core.autocrlf`로 받으면 작업 폴더 파일이 CRLF라 해시가 달라진다. `git show HEAD:<경로> | sha256sum`으로 확인한다

### v1 → v2에서 바뀐 정답 표기(D1~D5)

| 규칙 | 내용 | 바뀐 조건 |
|---|---|---:|
| N1 | BETWEEN 값은 `{"lower": …, "upper": …}` 하나로 | 1 |
| N3 | 필드는 `configs/condition_field_map_v1.json`의 닫힌 18개만, `field`와 `category`는 같은 값 | 35 |
| S1 | 근거 앞 항목 기호("-", "○", "※", "1.", "가.")를 뺀다 | 8 |
| S2 | 수량 조건에서만 기준 시점 문구("공고일 기준")를 뺀다 | 2 |
| S3 | 수량 조건에서만 뒤 일반 명사("기업", "사업자")를 뺀다 | 5 |

그 결과 학습·시험의 필드 종류가 **47종 → 19종**(닫힌 18개 + 분류 안 된 1건)으로 줄었다. 시스템 지시문과 자격 문장(입력)은 v1과 글자까지 같다.

## 3. 형식

v1과 같다(`format_version: sft-conditions-1`). 한 줄에 예시 하나(JSONL), `messages`(system·user·assistant)와 `metadata`(`notice_id`·`source_system`·`source_field`·`condition_count`·`format_version`).

- assistant 답은 `{"conditions": [...]}`이고 조건마다 `condition_type`·`category`·`field`·`operator`·`value`·`unit`·`raw_text`다
- 문자 위치는 모델이 내지 않는다. 채점 도구가 `raw_text`를 원문에서 찾아 붙인다
- `train_plus_silver.jsonl`의 은 라벨 줄만 `metadata.label_source: "SILVER_AI_ADJUDICATED"`가 붙는다. 이 값이 없는 줄은 정답(팀 검수)이다
- 학습 스크립트(`tools/sft_train_qlora.py`)는 `metadata`를 빼고 prompt(system·user)/completion(assistant)으로 바꿔 답에만 손실을 건다

## 4. 크기와 분할

| 묶음 | 공고 | 조건 | 라벨 | 쓰임 |
|---|---:|---:|---|---|
| `test.jsonl` | 6 | 23 | 정답 | **마지막 비교 전용.** 학습·프롬프트 조정·하이퍼파라미터 고르기에 쓰지 않는다 |
| `train_all.jsonl` | 24 | 93 | 정답 | 최종 어댑터 |
| `cv/fold_0..3` | 18 학습 / 6 검증 | 검증 23·17·35·18 | 정답 | 공고 단위 4겹 교차 검증 |
| `train_plus_silver.jsonl` | 48 | 201 | 정답 24 + 은 24(108조건) | 비교 실험만. 결과는 따로 적는다 |
| `train_plus_silver2.jsonl` | 148 | 717 | 정답 24 + 은 1차 24 + 은 2차 100(516조건) | 비교 실험만(2026-11-30 추가, D11) |
| `train_plus_silver2_syn.jsonl` | 159 | 762 | 위 + 합성 11(45조건, `synthetic_v1.jsonl`) | 비교 실험만(2026-11-30 추가, D11) |

- 분할은 v1과 **같다**(공고 단위, 시드 `20261129`). 시험 공고 6건도 같아서 v1·v2 점수를 같은 공고 위에서 견줄 수 있다. 목록은 `manifest.json`의 `split.test`
- 자격 문장 길이(글자): 정답 학습 최대 519·중앙 79, 시험 최대 151·중앙 46, 은 라벨 최대 532·중앙 96. 시스템 지시까지 합친 예시는 가장 긴 것이 약 4,100자다
- 조건 유형: 정답 학습 ELIGIBILITY 89 · EXCLUSION 3 · PREFERENCE 1. 시험 ELIGIBILITY 21 · PREFERENCE 2. 은 라벨 ELIGIBILITY 100 · EXCLUSION 1 · PREFERENCE 7
- 필드(정답 학습 93): BUSINESS_TYPE 27 · QUALITATIVE_QUALIFICATION 10 · BUSINESS_LOCATION 8 · INDUSTRY 8 · BUSINESS_AGE 7 · INTELLECTUAL_PROPERTY 4 · 그 밖 12종 각 1~3. 분류 안 된 조건 1건(`UNCLASSIFIED`, 필드·연산자 없음, "지원제외 대상 : … 시행령 준용")
- 필드(시험 23): BUSINESS_LOCATION 6 · BUSINESS_TYPE 5 · QUALITATIVE_QUALIFICATION 4 · APPLICANT_ADDRESS 2 · PARTICIPATION_HISTORY 2 · INDUSTRY 2 · BUSINESS_AGE 2
- 필드(은 라벨 108): BUSINESS_TYPE 21 · QUALITATIVE_QUALIFICATION 20 · INDUSTRY 14 · BUSINESS_LOCATION 10 · APPLICANT_TYPE 10 · BUSINESS_AGE 9 · BUSINESS_REGISTRATION 8 · 그 밖 9종 각 1~5. 정답 학습보다 정성 요건·업종·신청자 유형이 많다

### 은 라벨 24건 만든 법(D8)

1. 공고 고르기(`selection.json`): 2026-11-25 입력 풀에서 40자 미만·조건 표시말 없음·대표 표본 100건·이미 고른 공고와 원문 같은 것을 빼고 2,760건 남김. 기관(기업마당/K-Startup) × 길이(74자·140자로 나눈 짧음/중간/긺) 6칸에서 4건씩, 시드 `20261129`
2. 작성자 A(Claude Opus 5.5)가 초안 98조건(`labels_draft_a.json`). 근거는 원문 인용으로 쓰고 위치는 도구가 찾음
3. 판사 gpt-6-luna(`judge_luna.jsonl`): OK 60 · FIX 37 · DROP 1(OK 비율 0.61), 누락 17건 제안
4. 작성자 조정(`adjudication.json`): 수정 8 · 삭제 1 · 추가 11을 받아 최종 108조건. 정답 v1.1의 필드 선택을 바꾸자는 의견은 받지 않음
5. 도구: `tools/silver_labels.py resolve|judge|finalize|sft`(마지막 `sft`가 `train_plus_silver.jsonl`을 씀)

**사람 검수 전**이다. AI가 쓰고 AI가 보고 AI가 고쳤으므로 같은 쪽으로 틀린 것은 걸러지지 않았을 수 있다.

### 은 라벨 2차 100건과 합성 11건(D11, 2026-11-30)

- 은 2차(`data/goldsets/conditions/expansion_v2/`)
  - 1차와 같은 방식이다. 다만 공고를 **정성 요건·신청자 유형 표현이 많은 순**으로 골랐다(`--priority qual`, 1,000자 이하, 1차 24건 뺌)
  - 초안 505조건을 판사가 봤다: OK 293 · FIX 207 · DROP 5
  - 조정에서 수정 32 · 삭제 1 · 추가 12를 받아 516조건이 됐다
  - 필드는 QUALITATIVE_QUALIFICATION 128 · BUSINESS_TYPE 85 · BUSINESS_LOCATION 63 · APPLICANT_TYPE 33 · BUSINESS_AGE 33 · INDUSTRY 30 · 그 밖 11종이다. 참여 이력 14, 인증 15, 채용 17, 서류 14가 새로 생겼다
  - 길이는 중앙값 119자, 최대 981자다
- 합성 11건(`synthetic_v1.jsonl`, `tools/sft_synthetic_variants.py`)
  - 정답 학습 24에서 숫자(업력·나이·인원)나 시도 이름 하나를 근거와 값에서 같이 바꿨다
  - `label_source: SYNTHETIC_FROM_GOLD`, `synthetic_of`로 원 공고를 적는다
- 고른 방식이 치우쳐 있으므로 은 2차는 공고 풀을 대표하지 않는다. 자세한 것은 결정 기록 §3-1

## 5. 검증

2026-11-30에 다시 쟀다.

| 점검 | 결과 |
|---|---|
| 다시 만들기(정답 v1.2 + `build_sft_dataset.build`) | `manifest.json`의 파일 해시 10개와 모두 같음 |
| 공고 겹침(시험↔학습, 겹 검증↔학습, 시험↔은 라벨) | 0건 |
| 글자 10-그램 겹침(기준 0.5 미만) | 시험↔정답 학습 최대 0.25 · 겹 0~3 최대 0.057·0.034·0.087·0.000 · **시험↔은 라벨 최대 0.333** |
| 채점 경로(정답을 그대로 예측으로, `--oracle --policy 1.2.0`) | 시험 F1 1.000, train_all F1 0.989 |
| 학습 스크립트 점검(`tools/test_sft_train_qlora.py`) | 시험 공고가 학습 파일에 섞이면 멈춤, 분할별 건수 맞음 |

- 0.989인 이유는 v1과 같다. 한 공고에서 같은 근거 문구가 두 번 나오고 정답은 두 번째를 가리킨다. 모델 점수의 상한으로 본다
- 시험↔은 라벨 0.333도 기관 공통 문구가 겹친 것이고 같은 공고는 없다
- 은 2차·합성(2026-11-30): 시험↔은 2차 10-그램 최대 0.25이고 같은 공고는 없다. 합성은 학습 24에서만 만들었다. `sft_train_qlora.py --dry-run --train train_plus_silver2_syn`은 159건(정답 24·은 124·합성 11), 시험 6건 제외로 통과했다
  - 정답 학습 쪽 `BIZINFO:PBLN_000000000128028`이 은 2차와 0.587로 겹친다. 시험이 아니라 그대로 두었다

### 참고 점수(정책 1.2.0, 같은 시험 6건)

| 예측 | 정답 학습 24 | 시험 6 | 은 라벨 24 |
|---|---:|---:|---:|
| 규칙 v1 고정 기준선 | 0.126 | 0.229 | |
| 규칙 v3(R1~R10) | 0.458 | 0.294 | 0.173 |
| 규칙 v4(v3 + R11~R17 + C1) | 0.452 | **0.343** | 0.304 |

쉬운 점수(필드 있음 판정, 참고)는 규칙 v4가 시험 6 F1 0.667, 전체 30 0.618(업력만 0.800)이다. 두 방식 설명은 결정 기록 §2-1(D10).

QLoRA 어댑터가 이 수치, 특히 같은 프롬프트의 `base`보다 나아야 의미가 있다. 규칙은 학습 24에서만 골랐다(D9).

## 6. 한계

- **매우 작다.** 정답 30건·116조건. 시험 6건은 공고 하나가 F1을 크게 흔든다. `base` 대비 이득이 측정되지 않으면 튜닝 모델을 주장하지 않는다(§6.2)
- 정답 v1.2는 **팀 검수 뒤 사용자가 정한 정규화**를 더한 것이다. 정규화 규칙(특히 닫힌 18필드)은 팀 검토 전이다
- 은 라벨은 사람 검수 전이다. 은 라벨로 학습한 결과는 "은 라벨 포함"으로 따로 적고, 은 라벨 24건 점수는 공식 점수로 쓰지 않는다
- 개발용 정답이다. 최종 성능 주장은 독립 평가용 정답이 생긴 뒤에 한다
- 자격 필드 API 문장만 있다. 첨부 본문의 표·개조식은 없다
- 비무작위 표본이고 창업 분야로 치우쳐 있다. 은 라벨은 기관·길이로 층을 나눴지만 분야는 맞추지 않았다
- 합성 변형은 넣지 않았다

## 7. 공개와 라이선스

v1과 같다.

- **이 데이터셋은 공개하지 않는다**(공고 본문 재배포 가능 여부 확인 전). 저장소 안에서만 쓴다
- 공개할 수 있는 것은 어댑터와 이 카드의 요약 수치다. 공개 전에 베이스 모델 라이선스, 공고 이용 조건, 은 라벨을 만든 외부 모델(gpt-6-luna)의 이용 약관을 확인한다
- 공공기관 담당자 연락처는 원문에 있어도 카드·문서에 옮기지 않는다

## 8. 다시 만들기

```bash
python tools/build_gold_v12.py --check            # 쓰지 않고 v1.1 → v1.2 바뀐 건수만(N3 35·S1 8·S3 5·S2 2·N1 1)
python -c "import sys; sys.path.insert(0,'tools'); import build_sft_dataset as b; from pathlib import Path; b.build(b.ROOT / 'data/goldsets/conditions/v1.2/20261129/final30/development', b.ROOT / 'data/sft/conditions_v2')"
python tools/silver_labels.py sft                 # train_plus_silver.jsonl(정답 학습 24 + 은 24)
python tools/sft_eval_model.py --split test --oracle --policy 1.2.0 --sft-dir data/sft/conditions_v2   # 채점 경로 점검
python tools/sft_train_qlora.py --base-model <모델 ID> --dry-run --tokens   # 학습 전 분할·길이 점검
```

- `build_sft_dataset.py`의 명령줄은 아직 정답 v1.1(`conditions_v1`)만 만든다. v2는 위 두 번째 줄처럼 함수를 직접 부른다
- `--oracle`은 `data/eval/sft_oracle_test_<날짜>.json`을 쓴다. 점검만 할 때는 `--out`으로 다른 곳에 둔다
