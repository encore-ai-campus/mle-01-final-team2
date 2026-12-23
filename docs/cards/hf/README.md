# Hugging Face 공개용 README 초안

2026-12-23 작성. 세 모델 모두 **아직 공개하지 않았다.** 아래 점검이 끝나고 팀장이 승인하면 올린다.

| 모델 | 초안 | 내부 근거 |
|---|---|---|
| 검색 임베딩 | [README](jiwongak-embeddinggemma-2-ft-nat/README.md) | [모델 카드](../MODEL_CARD_embeddinggemma2_ft_nat.md) |
| 조건 추출 어댑터 | [README](qwen35-v3-r16/README.md) | [모델 카드](../MODEL_CARD_qwen35_9b_v3_r16.md) |
| 가드 어댑터(운영 미사용) | [README](qwen35-9b-guard-r16/README.md), [프롬프트](qwen35-9b-guard-r16/prompts.json) | [재학습 기록 11절](../../plan/PLAN_가드9B_재학습_v0.1.md) |

## 공개 방법

**비공개 저장소를 공개로 바꾸지 말고 새 저장소를 만든다.** 지금 임베딩 저장소의 자동 생성 README에는 학습에 쓴 공고 문장이 들어 있고, 전화번호 꼴 4건과 이메일 꼴 7건도 있다. README를 고쳐도 커밋 기록에 예전 내용이 남는다.

## 공개 전 점검

| 항목 | 상태 |
|---|---|
| 기본 모델 라이선스(둘 다 Apache-2.0) | 확인함(12-23) |
| 기업마당 자료로 학습한 가중치를 공개해도 되는지 | 문의 필요 |
| OpenAI·Anthropic 약관: AI가 만든 라벨과 문장으로 학습한 모델의 공개 | 확인 필요. 조건 추출과 가드에 해당 |
| 임베딩의 학습 질문을 만든 모델(Qwen3.5-35B-A3B)의 라이선스 | Apache-2.0 확인함(12-23) |
| 어댑터가 학습 문장이나 연락처를 그대로 내는지 | 시험 필요. 가드 학습 자료에 전화번호 꼴 102건, 이메일 꼴 77건이 있음 |
| 올릴 파일의 비밀값 검사 | 필요 |
| 새 환경에서 예제 실행 | 임베딩은 로컬 가중치로 실행함(12-23). 어댑터 2개는 GPU가 필요해 미실행 |
| 초안의 `<계정>` 자리 채우기 | 필요 |

## 올릴 파일

- 임베딩: 가중치, 설정, 토크나이저, `1_Pooling`, `2_Normalize`, 새 README
- 어댑터: `adapter_model.safetensors`, `adapter_config.json`, 토크나이저, `chat_template.jinja`, 새 README. 가드는 `prompts.json`도 올린다
- 올리지 않을 것: `train.log`, `run_manifest.json`, 자동 생성된 README
