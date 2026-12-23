---
base_model: Qwen/Qwen3.5-9B
library_name: peft
pipeline_tag: text-generation
license: apache-2.0
language:
  - ko
tags:
  - lora
  - qlora
  - information-extraction
  - structured-output
  - korean
  - government-support-programs
---

# qwen35-v3-r16

정부 지원사업 공고의 신청 자격 문장을 조건 JSON으로 바꾸는 LoRA 어댑터입니다. `Qwen/Qwen3.5-9B`에 붙여 씁니다. 어댑터 크기는 87MB입니다.

A LoRA adapter for `Qwen/Qwen3.5-9B` that turns Korean eligibility text into structured condition JSON.

- 만든 곳: 지원각 프로젝트(팀 근거 it)
- 코드: https://github.com/encore-ai-campus/mle-01-final-team2

> **이 모델은 신청 자격을 판정하지 않습니다.** 조건 후보만 뽑습니다. 틀리거나 빠뜨린 조건이 있을 수 있으니 사람이 확인한 뒤 쓰세요.

## 사용법

우리는 24GB GPU(RTX A5000)에서 vLLM으로 돌렸습니다.

```bash
vllm serve Qwen/Qwen3.5-9B --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a \
  --dtype bfloat16 --language-model-only --max-model-len 4096 --max-num-seqs 2 \
  --enable-lora --max-lora-rank 16 --lora-modules qwen35-v3-r16=<계정>/qwen35-v3-r16
```

시스템 프롬프트는 학습 때와 같은 문장을 쓰고, 생각 모드는 끕니다.

```python
import json
from openai import OpenAI

SYSTEM = (
    "너는 정부 지원사업 공고의 신청 자격 문장을 조건 JSON으로 바꾸는 추출기다. "
    "문장에 적힌 조건만 뽑고 추측하지 않는다. 출력은 JSON 하나만 낸다: "
    '{"conditions": [{"condition_type": "ELIGIBILITY|EXCLUSION|...", "category": "...", "field": "...", '
    '"operator": "EQ|GTE|LTE|IN|...|null", "value": ..., "unit": "YEAR|...|null", "raw_text": "원문 그대로의 근거 문구"}]}. '
    "raw_text는 입력 문장에 있는 글자를 그대로 옮긴다. 값을 정할 수 없으면 operator·value·unit을 null로 둔다. 조건이 없으면 빈 목록."
)

client = OpenAI(base_url="http://localhost:8000/v1", api_key="EMPTY")
r = client.chat.completions.create(
    model="qwen35-v3-r16",
    temperature=0,
    max_tokens=1024,
    messages=[
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "서울특별시에 사업장을 둔 중소기업"},
    ],
    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
)
print(json.loads(r.choices[0].message.content))
```

출력 형식은 다음과 같습니다. 형식을 보여 주려고 쓴 예이며 실행 결과가 아닙니다.

```json
{"conditions": [
  {"condition_type": "ELIGIBILITY", "category": "BUSINESS_LOCATION", "field": "BUSINESS_LOCATION",
   "operator": "EQ", "value": "서울특별시", "unit": null, "raw_text": "서울특별시에 사업장을 둔"},
  {"condition_type": "ELIGIBILITY", "category": "BUSINESS_TYPE", "field": "BUSINESS_TYPE",
   "operator": "EQ", "value": "중소기업", "unit": null, "raw_text": "중소기업"}
]}
```

`raw_text`가 입력 문장에 그대로 있는지 코드로 확인하고, 없으면 그 조건은 버리는 것이 안전합니다.

## 평가

| 시험 | 기본 Qwen3.5-9B | 이 어댑터 |
|---|---:|---:|
| 공고 6건·조건 23개, 엄격 F1 | 0.293 | **0.512** |
| 정밀도 / 재현율 | 0.333 / 0.261 | 0.550 / 0.478 |

엄격 F1은 조건의 여러 항목과 근거 위치가 모두 맞아야 정답으로 셉니다. 다른 공고 20건(조건 143개)에서 조건을 찾아낸 정도만 보면 F1이 0.355였습니다.

## 학습

| 항목 | 값 |
|---|---|
| 방식 | QLoRA(NF4), bf16 연산, 모든 선형층, 답 부분만 학습 |
| 설정 | r 16, alpha 32, dropout 0.05, 학습률 2e-4, 4 epoch, 배치 1 × 누적 4, 시드 20261129 |
| 데이터 | 368건: 사람 정답 24, AI 라벨 283, 숫자·지역을 바꾼 합성 61 |
| 장비 | RTX A5000 24GB, 1,757초 |

AI 라벨 283건 가운데 163건은 gpt-6-luna가 만들었습니다. 120건은 Claude가 초안을 쓰고 gpt-6-luna가 검토했습니다. 학습 자료는 프로젝트 GitHub의 `data/sft/conditions_v3`에 있습니다.

어댑터 파일의 SHA-256은 `63b8bea408d216e4aa25f7b0eb258dbe85edcc410104b92ff0897cd43dd8016e`입니다.

## 한계

- 시험이 공고 6건으로 작고 모델을 고를 때도 썼습니다. 독립 시험이 아니므로 0.512를 일반 성능으로 보면 안 됩니다.
- 조건의 절반쯤은 놓치거나 틀립니다. 자동 판정에 바로 쓰지 마세요.
- 학습 자료의 77%는 AI가 라벨을 달아, 그 모델의 습관과 오류를 함께 배웠을 수 있습니다.
- 학습 자료에 "조건 없음"이 정답인 예가 없습니다. 조건이 없는 문장에서도 조건을 지어낼 수 있습니다.
- 학습할 때 검증 손실을 재지 않았습니다.

## 라이선스

기본 모델과 같은 Apache-2.0입니다. 이 저장소에는 기본 모델의 가중치가 없습니다. 공고 원문의 권리는 각 기관에 있습니다.
