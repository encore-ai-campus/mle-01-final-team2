# 양식 칸 정리 — 모델 + 코드 검증(혼합 방식) v0.1

2026-12-16 사용자 결정, 팀 검토 전. 지금은 OpenAI(`gpt-6-luna`)로 구조를 만들어 두고, 팀장님이 만드는 로컬 LoRA 어댑터가 나오면 **설정 한 줄만 바꿔** 같은 입력·같은 평가로 비교한다(강사님 의견: OpenAI보다 로컬 모델을 이 일에 맞게 파인튜닝해 비교).

## 1. 왜 바꾸나

신청서 초안 화면은 양식의 "채울 칸 목록"을 보여 주고, 입력한 값을 원본 HWP에 채운다. 지금 칸 목록은 규칙 추출(`tools/extract_form_fields.py`)이 만드는데,

- 사업계획서 뒷부분(주요거래처·영업현황·품질수준 등) 같은 구역을 통째로 놓치고
- 보기(□)를 일부만 뽑고(협력자금 "운전□ / 시설□"에서 시설만)
- "○○에서 기재", "2026. 9. ∼ 2027. 5." 같은 글자를 칸으로 잡는다.

모델은 "무엇이 칸인지"는 잘 보지만 "같은 이름의 칸 중 어느 것인지"는 자주 틀린다(시험에서 라벨을 짚었는데 실제로 안 들어가는 칸 44개). 그래서 일을 나눈다.

## 2. 구조

| 단계 | 누가 | 하는 일 | 코드 |
|---|---|---|---|
| ① 입력 만들기 | 코드(결정적) | kordoc 마크다운 + kordoc이 찾은 라벨 칸 후보 목록(번호·라벨·오른쪽 칸 글자·행열) | `build_input()` |
| ② 칸 정리 | 모델 `role=form_fields` | 서식 나눔(신청서·계획서·동의서), 사용자가 채울 칸, 이름, 종류(short·narrative·choice·manual), 보기, 묶음·구역 | `SYSTEM`, `LOut` |
| ③ 검증·칸 맞추기 | 코드 | kordoc dry-run으로 그 칸에 실제로 쓰는지 확인, 틀린 칸 번호는 같은 이름의 다른 칸으로 다시 붙임, 보기는 파일에 "보기□"가 한 곳뿐일 때만 ■ 표시 대상 | `resolve()` |
| ④ 저장 | 코드 | 규칙 추출과 **같은 모양**(row → parts → fields)의 `form_fields.jsonl` | `to_parts()` |

- 모델이 지어낸 칸은 ③에서 파일에 들어가지 않는다(후보에 없으면 "직접 채울 곳").
- 칸에는 `label`(원본에 채울 때 쓰는 kordoc 글자)과 `display`(화면 이름)를 따로 둔다. 화면은 `display`를 보여 준다.
- 서식이 여럿인데 칸이 모두 한 서식에 몰리면(나눔 실패) 그 파일은 규칙 결과를 쓴다.
- 모델이 실패한 파일도 규칙 결과를 그대로 쓴다(`fields_source: "rule"`).

파일: `api/services/form_fields_llm.py`(①~④), `tools/build_form_fields_llm.py`(일괄 실행·학습 데이터·평가), `config/models.yaml`의 `roles.form_fields`.

## 3. 돌리기·앱에 붙이기

```powershell
uv run python tools/build_form_fields_llm.py build                       # 앱이 쓰는 최신 규칙 결과의 HWP·HWPX 전부
uv run python tools/build_form_fields_llm.py build --only 128149_1 --out data/bizinfo/forms_llm/try
```

결과: `data/bizinfo/forms_llm/<시각>/form_fields.jsonl`, `llm_raw.jsonl`(모델 입력·정답·검증 결과), `manifest.json`(토큰 사용량).
앱에서 쓰려면 API 환경변수 `APP_FORMS_PATH=<그 form_fields.jsonl>`. 비우면 지금처럼 규칙 결과를 쓴다(기본값 변경 없음).

- 보내는 것: 공고 첨부 양식(공개 자료)만. 사용자가 올린 양식은 지금 단계에서 모델에 보내지 않는다(채워진 신청서면 개인정보가 갈 수 있음).
- 비용(시험 13개 파일): 입력 8.4만 + 출력 2.1만 토큰 ≈ $0.02. 파일당 8~18초. 공고 첨부는 미리 한 번 돌려 저장하므로 사용자는 기다리지 않는다.

## 4. 팀장님 어댑터로 바꾸는 법

1. 학습 데이터: `build` 결과로 `sft` 실행 → `data/sft/form_fields_v1/train.jsonl`(messages: system·user·assistant).
   - user는 ①의 입력 그대로, assistant는 ③에서 칸 번호를 고친 정답(`to_target`) — 모델이 틀린 칸 번호를 그대로 배우지 않게.
   - 은 라벨(OpenAI 출력)이다. 발표·모델 카드에 출처를 적는다. 입력이 잘린 파일(`truncated`)은 기본으로 뺀다.
   - `--test` 파일 목록(사람이 정답을 확인한 시험 세트)은 학습에서 빠진다.
2. 학습: 기존 `tools/sft_train_qlora.py`(정답 부분에만 손실) — 데이터 폴더만 바꾼다. 입력이 길다(최대 약 1.5만 토큰).
3. 서빙: 같은 기본 모델의 vLLM에 어댑터를 추가로 올린다(`--enable-lora --lora-modules form-fields=<경로>`).
   `config/models.yaml`에 provider 하나(model: form-fields)를 더하고 `roles.form_fields.primary`를 그것으로 바꾼다.
4. 비교: 같은 시험 세트로 `build --out ...` → `eval`.

## 5. 평가

```powershell
uv run python tools/build_form_fields_llm.py eval --gold data/sft/form_fields/gold.jsonl --pred data/bizinfo/forms_llm/<run>/llm_raw.jsonl
uv run python tools/build_form_fields_llm.py eval --gold data/sft/form_fields/gold.jsonl --pred data/bizinfo/forms/<run>/form_fields.jsonl   # 규칙 방식
```

- gold.jsonl(사람이 확인한 정답): `{"file": "<saved_as>", "fields": [{"name", "kind", "options"}]}`
- 지표: 칸 정밀도·재현율·F1(이름 정규화 일치), 맞춘 칸 중 원본에 들어가는 비율, 보기 목록 일치. 그 밖에 시간·토큰(manifest).
- 비교 대상: 규칙 방식 / 기본 9B / 어댑터 / OpenAI.

## 6. 시험 결과(13개 파일, 2026-12-16, form-fields-v2)

| | 규칙 방식 | 모델+검증 |
|---|---|---|
| 신청서·계획서 화면 칸 | 444 | 425 |
| 원본에 들어가는 칸(미리보기) | 317 | 258 |
| ■로 표시되는 보기 | 4 | 9 |

- 들어가는 칸 수는 규칙이 더 많지만, 규칙 쪽에는 잡음 칸이 섞여 있고 모델 쪽은 놓친 구역·보기를 잡는다. **어느 쪽이 맞는지는 정답 세트(gold) 없이는 말할 수 없다** — 다음 할 일이 정답 세트다.
- 모델 쪽 약점: 숫자 칸(자산총액 등)을 manual로 돌리는 일, 큰 양식(128091) 입력 잘림, 같은 이름 칸 고르기(③이 10곳까지 다시 맞춤).

## 7. 남은 일

1. 시험 세트 20~30개 고르고 사람 정답(gold.jsonl) 만들기 — 학습에서 뺀다.
2. 전체 공고 첨부 양식 `build`(약 360개, 1달러 안쪽) → 은 라벨 학습 데이터.
3. 정답 세트로 규칙 vs OpenAI 비교, 팀장님 어댑터가 나오면 같은 표에 추가.
4. 앱 기본값을 모델 결과로 바꿀지는 3의 숫자를 보고 팀이 정한다.
