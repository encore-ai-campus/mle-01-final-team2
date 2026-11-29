# 데이터 카드: 조건 추출 SFT 데이터 v1 (`sft-conditions-1`)

- 상태: 사용자 결정(2026-11-29, 팀 검토 전). 분할 비율·오염 기준·출력 형식은 팀 검토에서 바뀔 수 있다
- 다음 버전: `docs/cards/DATA_CARD_sft_conditions_v2.md`(정답 v1.2·정책 1.2.0·은 라벨 묶음). QLoRA 학습은 v2를 쓴다
- 만든 도구: `python tools/build_sft_dataset.py` (같은 정답·같은 시드면 같은 파일. 파일 해시는 `data/sft/conditions_v1/manifest.json`)
- 근거 설계: 기초 설계 §6.1(모델 트랙)·§6.2(학습 데이터)·§6.5(변형 비교)

## 1. 목적

정부 지원사업 공고의 **신청 자격 문장 → 조건 JSON** 추출기를 미세조정(LoRA/QLoRA)하고, 같은 시험 셋으로 `base`·`qlora`·`qlora_awq`를 비교한다.

- 모델은 판정하지 않는다. 판정은 규칙 평가기(기초 설계 §7.1)가 한다. 모델 오류는 "조건을 잘못 읽은 것"으로 나타나고 검수 큐에서 잡는다
- 쓰면 안 되는 곳: 자격 판정을 모델 출력만으로 내리는 용도, 공고 원문 재배포

## 2. 출처와 수집 시점

| 항목 | 값 |
|---|---|
| 정답 | `data/goldsets/conditions/v1.1/20261126/final30/development/reviewed_condition_gold.jsonl`(SHA-256 `8450df33…2ee76`) |
| 정답 스키마 | 1.1, 평가 정책 1.1.0(`configs/condition_evaluation_v11_development.json`) |
| 원문 | 기업마당·K-Startup 공고 API의 자격 필드(`condition_texts.eligibility.text`). 첨부 파일 원문은 들어 있지 않다 |
| 원문 수집 | 2026-11-25 스냅숏(정답 manifest의 `normalized_snapshot`) |
| 라벨 | 팀 검수자가 검수한 조건 116개(`review_status=VERIFIED` 전부) |

## 3. 형식

한 줄에 예시 하나(JSONL).

```json
{"messages": [
  {"role": "system", "content": "너는 정부 지원사업 공고의 신청 자격 문장을 조건 JSON으로 바꾸는 추출기다. ..."},
  {"role": "user", "content": "<공고 자격 문장 원문>"},
  {"role": "assistant", "content": "{\"conditions\": [{\"condition_type\": \"ELIGIBILITY\", \"category\": \"...\", \"field\": \"BUSINESS_AGE\", \"operator\": \"LTE\", \"value\": 7, \"unit\": \"YEAR\", \"raw_text\": \"...\"}]}"}],
 "metadata": {"notice_id": "...", "source_system": "...", "source_field": "...", "condition_count": 3, "format_version": "sft-conditions-1"}}
```

- assistant 필드는 평가기의 공통 비교 필드(조건 유형·범주·필드·연산자·값·단위)와 근거 문구(`raw_text`)다
- **문자 위치(오프셋)는 모델에 맡기지 않는다.** 모델은 원문 글자 그대로의 근거 문구를 내고, 채점 도구가 원문에서 찾아 위치를 붙인다
- AND/OR 논리 구조는 v1에 넣지 않았다(논리 지표는 아직 재지 않는다)

## 4. 크기와 분할

| 묶음 | 공고 | 조건 | 쓰임 |
|---|---:|---:|---|
| `test.jsonl` | 6 | 23 | **최종 시험 전용.** 학습·프롬프트 조정·하이퍼파라미터 선택에 쓰지 않는다 |
| `train_all.jsonl` | 24 | 93 | 최종 어댑터 학습 |
| `cv/fold_0..3` | 18 학습 / 6 검증 | 검증 23·17·35·18 | 공고 단위 4겹 교차 검증(하이퍼파라미터 선택) |

- 분할 단위는 **공고**다. 원문이 같은 공고는 한 묶음으로 같은 쪽에 둔다(현재 30건은 원문이 모두 다르다)
- 시드 `20261129`의 해시 순서로 정한다. 시험 공고 목록은 `manifest.json`의 `split.test`
- 조건 유형: 학습 쪽 기준 ELIGIBILITY 89 · EXCLUSION 3 · PREFERENCE 1. 필드는 47종이고 BUSINESS_TYPE(32)·BUSINESS_LOCATION(14)·BUSINESS_AGE(9)·INDUSTRY(8)에 몰려 있으며 절반 넘는 필드가 1개뿐이다

## 5. 검증

| 점검 | 결과 |
|---|---|
| 공고 겹침(시험↔학습, 각 겹 검증↔학습) | 0건 |
| 글자 10-그램 겹침 비율(기준 0.5 미만) | 시험 최대 0.25, 겹 0~3 최대 0.057·0.034·0.087·0.000 |
| 변환·채점 경로(정답을 그대로 예측으로 넣기, `sft_eval_model.py --oracle`) | 시험 F1 1.000, train_all F1 0.989 |
| 참고: 기존 규칙 추출기 v1을 같은 시험 6건에 | P 0.250 · R 0.130 · F1 0.171 |

- 0.989인 이유: 한 공고에서 같은 근거 문구가 두 번 나오고 정답은 두 번째 위치를 가리킨다. 문구로 위치를 찾는 방식의 한계라 해당 조건은 "근거 불일치"로 부분 일치가 된다. 모델 점수의 상한으로 본다
- 시험 겹침 0.25는 짧은 시험 문장 하나(BIZINFO:PBLN_000000000118927)가 기업마당 공통 꼬리말("※ 자세한 지원대상 공고문 참조" 류)을 학습 쪽과 공유해서다. 조건 내용이 겹친 것은 아니다

## 6. 한계

- **매우 작다.** 30건·116조건으로는 SFT 효과가 작거나 측정 오차 안에 묻힐 수 있다. 시험 6건은 공고 하나가 F1을 크게 흔든다. 기초 설계 §6.2대로 `base` 대비 이득이 측정되지 않으면 튜닝 모델을 주장하지 않는다
- 개발용 정답이다. 독립 평가용(평가 셋)이 아니므로 최종 성능 주장은 평가용 정답이 생긴 뒤에 한다
- 자격 필드 API 문장만 있다. 첨부(HWP/PDF) 본문의 표·개조식은 들어 있지 않다
- 비무작위 표본이고 창업 분야로 치우쳐 있다
- 합성 변형은 아직 넣지 않았다. 넣더라도 평가는 실제 문장만으로 한다(§6.2)

## 7. 공개와 라이선스

- **이 데이터셋은 공개하지 않는다**(공고 본문 재배포 가능 여부 확인 전, 기초 설계 §6.1-6·§10 #16). 저장소 안에서만 쓴다
- 공개할 수 있는 것은 어댑터와 이 카드의 요약 수치다. 공개 전에 베이스 모델 라이선스와 공고 이용 조건을 확인한다
- 공공기관 담당자 연락처 등 개인 정보는 정답 원문에 있어도 카드·문서에 옮기지 않는다

## 8. 다시 만들기

```bash
python tools/build_sft_dataset.py                  # data/sft/conditions_v1/ 생성, 오염 점검 실패면 종료 코드 1
python tools/build_sft_dataset.py --check          # 쓰지 않고 분할·점검만
python tools/sft_eval_model.py --split test --oracle   # 채점 경로 점검
python tools/sft_eval_model.py --split test --label base --mlflow   # VLLM_* 설정 후 베이스 측정
```
