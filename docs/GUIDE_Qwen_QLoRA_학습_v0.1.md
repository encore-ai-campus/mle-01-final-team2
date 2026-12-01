# Qwen 소형 모델 QLoRA 학습 안내 v0.1 (조건 추출기)

- 작성일: 2026-11-30 · 상태: 사용자 결정(2026-11-30, 팀 검토 전). 기본 하이퍼파라미터와 순서는 팀 검토에서 바뀔 수 있다
- 근거: 기초 설계 §6.1(모델 트랙)·§6.2(학습 데이터)·§6.5(변형 비교), 데이터 카드 `docs/cards/DATA_CARD_sft_conditions_v2.md`(이 안내가 쓰는 v2) · `DATA_CARD_sft_conditions_v1.md`(정답 v1.1)
- 도구: `tools/sft_train_qlora.py`(학습) · `tools/sft_compare_models.py`(비교) · `tools/sft_eval_model.py`(채점) · `tools/measure_llm_serving.py`(서빙 벤치마크)

## 1. 무엇을 학습하나

공고의 **신청 자격 문장 → 조건 JSON**(조건 유형·범주·필드·연산자·값·단위·근거 문구) 추출기다. 판정은 모델이 하지 않는다(규칙 평가기).
설명 생성(`answer`)용 학습 데이터는 아직 없다.

| 데이터(`data/sft/conditions_v2`) | 공고 | 쓰임 |
|---|---:|---|
| `train_all.jsonl` | 24(정답) | 최종 어댑터 |
| `train_plus_silver.jsonl` | 48(정답 24 + 은 24) | 비교 실험. 은 라벨은 사람 검수 전이라 결과를 따로 적는다 |
| `train_plus_silver2.jsonl` | 148(정답 24 + 은 124) | 비교 실험. 은 2차 100건은 정성 요건이 많은 공고로 골랐다 |
| `train_plus_silver2_syn.jsonl` | 159(위 + 합성 11) | 비교 실험. 합성은 정답 학습 24의 숫자·지역만 바꾼 것 |
| `cv/fold_0..3` | 학습 18 / 검증 6 | 하이퍼파라미터 고르기(eval loss) |
| `test.jsonl` | 6 | **마지막 비교에만.** 학습 스크립트는 시험 공고가 섞이면 멈춘다 |

데이터가 매우 작다. **base보다 나아진 것이 측정되지 않으면 튜닝 모델을 주장하지 않는다**(§6.2).

## 2. 순서 (RunPod)

1. **Pod 만들기**: PyTorch 이미지, GPU 24GB급 1장이면 4B 이하 QLoRA에 넉넉하다. 디스크 50GB 이상. 크기·GPU는 예산에 맞춰 팀이 정한다
2. **저장소 받기와 설치**
   ```bash
   git clone <저장소> && cd mle-01-final-team2
   pip install -r deploy/runpod/requirements-train.txt
   ```
   `data/sft/`는 git에 있어 따로 올릴 것이 없다. `.env`는 올리지 않는다
3. **베이스 모델 고르기**: 허깅페이스에서 Qwen 계열 소형 **지시(Instruct) 모델**의 정확한 ID를 확인해 `--base-model`에 넣는다
   - 생각(thinking) 모드가 있는 모델은 출력 앞에 생각 글이 붙을 수 있다. 서빙할 때 생각 모드를 끄거나, 채점 전에 출력이 JSON 하나인지 확인한다
4. **데이터·길이 점검**
   ```bash
   python tools/sft_train_qlora.py --base-model <모델 ID> --dry-run --tokens
   ```
   `--max-length`(기본 4096)를 넘는 예시가 있으면 1로 끝난다. 값을 올리거나 이유를 확인한다
5. **base 먼저 재기**(학습 전): vLLM으로 베이스를 띄우고 프롬프트 팔만 잰다
   ```bash
   vllm serve <모델 ID> --port 8000 --api-key <임의 키> &
   export VLLM_BASE_URL=http://localhost:8000/v1 VLLM_MODEL=<모델 ID> VLLM_API_KEY=<임의 키>
   python tools/sft_compare_models.py --split test --arms base,fields,fields-shot2 --mlflow
   ```
   - **5a. 구조화 출력 비교**(같은 서버, 끈 것과 켠 것): 조건 목록 JSON 스키마(`sft_eval_model.condition_output_schema`, 필드 18개·연산자·조건 유형 enum)를 요청에 실어 JSON 파싱 실패가 없어지는지, F1이 떨어지지 않는지 본다
     ```bash
     pip show vllm | grep Version   # 판에 따라 방식을 고른다
     python tools/sft_compare_models.py --split test --arms base,fields --structured off --mlflow
     python tools/sft_compare_models.py --split test --arms base,fields --structured json_schema --mlflow
     # vLLM 0.10대 이하(response_format json_schema가 안 먹는 옛 판)면: --structured guided_json
     ```
     - json_schema는 `response_format: {type: json_schema}`(vLLM 최근판·OpenAI 형식), guided_json은 요청 본문 맨 위의 vLLM 확장 필드다(옛 판. 최근판은 받지 않거나 무시한다)
     - 결과 `data/eval/sft_compare_test_p120_json_schema_<날짜>.json`의 `parse_ok_rate`·엄격 F1·`latency_p50_s`를 off 결과와 견준다. 파싱 성공률이 오르고 엄격 F1이 떨어지지 않을 때만 켠다
     - 켜기로 하면 API 서버 `.env`에 `VLLM_STRUCTURED_OUTPUT=json_schema`(또는 guided_json)를 넣는다(`config/models.yaml`). vLLM 경로(`VLLM_DATA_POLICY`가 self_hosted)에서만 먹고, 로컬 게이트웨이(OpenAI 경로)는 guided_json을 빼므로 켜지 않는다. 기본은 off(측정 전)
   - **5b. 서빙 벤치마크**(선택, KPI P-01·P-05·P-06): prefix caching 끈 서버와 켠 서버를 같은 GPU에 나눠 띄우고 동시 요청 1·4·16에서 TTFT·TPOT·ITL·goodput·출력 100만 토큰당 비용을 잰다. 조건 추출 프롬프트는 시스템 지시(+필드 목록)가 길고 같아 캐시 효과가 클 수 있다
     ```bash
     # 최근 vLLM(V1 엔진)은 prefix caching이 기본으로 켜져 있어 끈 쪽은 명시해 끈다. 두 서버가 GPU를 나눠 쓰게 0.45씩
     vllm serve <모델 ID> --port 8000 --api-key <임의 키> --no-enable-prefix-caching --gpu-memory-utilization 0.45 &
     vllm serve <모델 ID> --port 8001 --api-key <임의 키> --enable-prefix-caching --gpu-memory-utilization 0.45 &
     python tools/measure_llm_serving.py --base-url http://localhost:8000/v1 --model <모델 ID> --label cache-off \
         --compare-base-url http://localhost:8001/v1 --compare-label cache-on --fields --concurrency 1,4,16 \
         --slo-ttft-ms 2000 --slo-tpot-ms 100 --gpu-hourly-usd <Pod 시간당 요금> --mlflow
     ```
     - GPU 메모리가 모자라면 한 번에 하나씩 띄워 `--label`·`--out`을 달리해 두 번 재고 `--compare-files A.json B.json`으로 견준다
     - 결과: `data/eval/llm_serving_<날짜>.json`(단계별 p50·p95, `comparison`의 B/A 비율, `/metrics`에서 읽은 prefix cache 적중률). 시험 공고가 6건이라 프롬프트를 돌려 쓰므로 캐시 적중률이 실제보다 높게 나올 수 있다. 다양한 프롬프트로 보려면 `--split train_plus_silver2`(148건)도 잰다
     - 비용은 `시간당 요금 ÷ (출력 토큰/초 × 3600) × 100만`으로 계산한 값이다(청구액 아님). 첫 요청 영향은 `warmup`에 따로 남는다
6. **하이퍼파라미터 고르기**(선택): `--train fold0`~`fold3`로 돌려 검증 손실(`eval_loss_by_epoch`)을 본다. 바꿔 볼 것은 `--epochs`·`--lr`·`--r` 정도
7. **최종 학습**
   ```bash
   python tools/sft_train_qlora.py --base-model <모델 ID> --train train_all --mlflow
   ```
   산출: `outputs/sft/qwen-cond-<모델>-train_all-r16/`(어댑터, `run_manifest.json`). `outputs/`는 git에 올리지 않는다
8. **어댑터 붙여 비교**: `run_manifest.json`의 `serve` 줄대로 띄운다
   ```bash
   vllm serve <모델 ID> --enable-lora --lora-modules qwen-cond-...=outputs/sft/qwen-cond-... --max-lora-rank 16 --api-key <임의 키> &
   python tools/sft_compare_models.py --split test --arms base,fields,qlora,qlora-fields --adapter-model qwen-cond-... --mlflow
   ```
9. **은 라벨 비교**(여유 있으면): `--train train_plus_silver`로 한 번 더 학습해 같은 시험 셋에서 잰다
   - 데이터를 늘린 효과를 보려면 `--train train_plus_silver2`, `--train train_plus_silver2_syn`도 학습해 견준다. 같은 시험 6건, 같은 하이퍼파라미터로 잰다
   - 시험이 6건뿐이라 차이가 작으면 우연일 수 있다. 쉬운 F1의 필드별 점수(정성 요건·신청자 유형)를 같이 본다
   - 표에는 엄격 F1(공식)과 쉬운 F1(필드 있음 판정, 참고)·업력 쉬운 F1이 같이 나온다. 모델을 고를 때는 엄격 F1만 본다
10. **기록**: `data/eval/sft_compare_test_<날짜>.json`·`.md`와 각 `run_manifest.json`을 모델 카드(`docs/cards/MODEL_CARD_template.md`)에 옮긴다. Pod는 끝나면 멈춘다(비용)

## 3. 기본값과 이유

| 값 | 기본 | 이유 |
|---|---|---|
| 양자화 | 4비트 NF4 + double quant, 계산 bf16(안 되면 fp16) | QLoRA 표준 설정 |
| LoRA | r 16 · alpha 32 · dropout 0.05 · 모든 선형층 | vLLM 기본 `--max-lora-rank` 16에 맞춤. r을 올리면 서빙 때 같이 올린다 |
| 학습 | 에폭 4 · 학습률 2e-4(cosine, warmup 10%) · 배치 1 × 누적 4 | 예시가 24건뿐이라 한 에폭이 6스텝이다. 과적합은 교차 검증 손실로 본다 |
| 손실 | 답(조건 JSON)에만 | 시스템 지시·자격 문장은 외우지 않게 |
| 길이 | 4096 토큰 | 가장 긴 예시가 약 3,600자 |
| 시드 | 20261129 | 데이터 분할과 같은 시드 |

- 서빙은 베이스를 bf16으로 올리고 어댑터를 붙인다(학습은 4비트 베이스 위에서 했다). 양자화 모델(AWQ 등)로 바꾸는 단계는 base·qlora 비교가 끝난 뒤 따로 잰다(§6.5)

## 4. 지키는 것

- 시험 6건은 학습·프롬프트 조정·하이퍼파라미터 고르기에 쓰지 않는다(스크립트가 막는다)
- 공고 원문이 든 데이터셋·어댑터는 공개 전에 베이스 라이선스와 공고 이용 조건을 확인한다(데이터 카드 §7)
- 키는 환경 변수로만 넣고 파일·출력에 남기지 않는다. `VLLM_API_KEY`는 Pod 안에서만 쓰는 임의 값이면 된다
