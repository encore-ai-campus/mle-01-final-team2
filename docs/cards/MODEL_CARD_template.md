---
# Hugging Face 모델 카드 틀. 어댑터 저장소의 README.md로 복사해 [채우기]를 채운다.
# base_model·license는 베이스 모델과 같게(기초 설계 §6.1-6). 데이터셋은 공개하지 않으므로 datasets는 비워 둔다.
base_model: "[채우기: 예 Qwen/Qwen3-<크기>]"
library_name: peft
license: "[채우기: 베이스 모델과 같은 라이선스]"
language:
  - ko
pipeline_tag: text-generation
tags:
  - lora
  - qlora
  - information-extraction
  - korean
  - government-support-programs
---

# 지원각 조건 추출 어댑터 `[채우기: 이름, 예 jiwongak-extract-qlora-r8]`

- 상태: 틀(2026-11-29, 팀 검토 전). 학습·측정 전이라 모든 수치 칸이 비어 있다
- 프로젝트: 지원각(팀 근거 it). 정부 지원사업 공고의 신청 자격 문장을 조건 JSON으로 바꾸는 `extract` 역할(기초 설계 §6.4)

## 하는 일과 하지 않는 일

- 한다: 공고 자격 문장 한 덩어리 → `{"conditions": [{condition_type, category, field, operator, value, unit, raw_text}]}`
- **하지 않는다: 자격 판정.** 판정(조건 충족(참고) / 조건 미충족 / 확인 필요)은 규칙 평가기(코드)가 한다. 이 모델 출력은 검수 큐를 거친 뒤에만 판정에 들어간다
- 쓰면 안 되는 곳: 모델 출력만으로 신청 가능 여부를 안내하는 용도, 법률 해석

## 학습

| 항목 | 값 |
|---|---|
| 베이스 | `[채우기]` (크기·리비전) |
| 방식 | `[채우기: LoRA bf16 / QLoRA 4bit]` (ADR-5: bf16 LoRA가 GPU에 들어가면 LoRA) |
| 데이터 | `sft-conditions-1` 학습 묶음 `train_all.jsonl` 24공고·93조건([데이터 카드](DATA_CARD_sft_conditions_v1.md)). 비공개 |
| 하이퍼파라미터 | r `[ ]` · alpha `[ ]` · dropout `[ ]` · target modules `[ ]` · lr `[ ]` · epoch `[ ]` · 최대 길이 `[ ]` (4겹 교차 검증 평균 F1로 선택) |
| 장비·시간·비용 | RunPod `[GPU]` · `[분]` · `[달러]` |
| 재현 | 학습 스크립트 커밋 `[채우기]`, 시드 `[ ]`, MLflow 실험 `sft-conditions` 실행 ID `[ ]` |

## 평가

- 시험 셋: `test.jsonl` 6공고·23조건(학습·조정에 쓰지 않음). 채점은 팀 평가기 정책 1.1.0(`tools/sft_eval_model.py`, 공통 필드 6개와 근거 위치가 모두 맞아야 정답)
- 채점 경로 상한(정답을 그대로 넣었을 때): 시험 F1 1.000

| 변형 | 정밀도 | 재현율 | F1 | JSON 성공률 | 지어낸 조건 | p50 지연 |
|---|---:|---:|---:|---:|---:|---:|
| 규칙 추출기 v1(참고) | 0.250 | 0.130 | 0.171 | — | `[ ]` | — |
| 규칙 v3 R1~R10(참고) | 0.273 | 0.130 | 0.176 | — | `[ ]` | — |
| `base` | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` |
| `base` + 허용 필드(`fields`) | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` |
| `base` + 허용 필드 + 예시 2·3개(`fields-shot2`·`fields-shot3`) | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` |
| `qlora`(또는 `lora`) 병합 16bit | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` |
| `qlora_awq` 4bit | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` | `[ ]` |
| 교차 검증 평균(4겹, `qlora`) | `[ ]` | `[ ]` | `[ ]` ± `[ ]` | `[ ]` | — | — |

- 한 번에 재기: `python tools/sft_compare_models.py --adapter-model extract [--mlflow]`. 표는 `data/eval/sft_compare_test_<날짜>.md`에 나온다. 모델을 부르기 전에 `--dry-run`으로 팔과 프롬프트 길이를 본다. 외부 모델 이름(gpt·claude 등)은 `--allow-external` 없이 막는다
- 하위 판정 영향(기초 설계 §6.5-4): 추출 결과를 규칙 평가기에 넣었을 때 판정 일치율 `[ ]`, "신청 가능" 오탐 `[ ]`
- **`base` 대비 이득이 측정 오차 밖이 아니면 튜닝 모델을 주장하지 않는다**(기초 설계 §6.2)

## 한계

- 학습 데이터가 30공고 수준으로 매우 작다. 시험 6건은 공고 하나가 F1을 크게 바꾼다
- 공고 API 자격 필드 문장으로만 학습했다. 첨부 본문 표·개조식에는 약할 수 있다
- 필드가 47종이고 절반 넘게 1번씩만 나온다. 드문 필드는 거의 배우지 못한다
- 근거 위치는 문구 찾기로 붙이므로 같은 문구가 여러 번 나오면 틀릴 수 있다

## 서빙

```bash
vllm serve [베이스] --enable-lora --lora-modules extract=[어댑터 폴더] --max-lora-rank [r 이상] \
  --max-model-len [ ] --dtype bfloat16 --api-key "$VLLM_API_KEY"
# 요청의 model 이름을 extract로 주면 이 어댑터를 쓴다
```

## 라이선스와 공개

- 어댑터 라이선스는 베이스와 같다: `[채우기]`
- 학습 데이터(공고 원문 포함)는 이용 조건 확인 전이라 공개하지 않는다
