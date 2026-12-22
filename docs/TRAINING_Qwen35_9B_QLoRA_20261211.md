# Qwen3.5-9B 조건 추출 QLoRA 학습 · 2026-12-11

## 결과

- RunPod NVIDIA RTX A5000 24GB에서 `nohup`으로 실행, 종료 코드 0. 학습 4 epoch, optimizer 24 steps, 118.6초. 평균 학습 손실 0.0804, PyTorch 최대 할당 메모리 13.75GB(십진수).
- 최종 어댑터: RunPod `/workspace/jiwongak-qlora-20261211/outputs/qwen35-9b-gold24-r16-nothink`. 로컬 `outputs/sft/qwen35-9b-gold24-r16-nothink/`에 복사했다. 두 어댑터 파일 SHA-256 `2952e01368731bc96c656a94841192fa065f9b27400a08dc1bce1a6c717c8d89` 일치. `outputs/`는 Git에서 제외된다.
- 저장한 어댑터를 4비트 베이스 모델과 다시 불러와 가상 문장 1건에 대해 지역·업력·기업 유형 조건을 포함한 JSON을 반환했다. 연결 확인이며 정량 평가가 아니다.
- 2026-12-11 후속 확인: A5000 vLLM에서 어댑터를 로드하고 기존 공고 6건으로 베이스와 비교했다. 표본·스냅샷 제한이 있는 [탐색 결과](EVAL_Qwen35_9B_QLoRA_vLLM_20261211.md)이며 동시 사용자 서빙은 아직 검증하지 않았다. 학습 손실은 학습 데이터의 값이며 일반화 성능을 보여 주지 않는다.

## 학습 데이터

- `data/sft/conditions_v2_rebased_20261208/train_all.jsonl`: 기업마당 12공고 + K-Startup 12공고, 사람 검수 정답 24건, 조건 93개. 조건 유형 ELIGIBILITY 89, EXCLUSION 3, PREFERENCE 1.
- 입력은 공고 API의 신청 자격 문장, 출력은 조건 종류·필드·연산자·값·단위·원문 근거를 담은 JSON. 첨부 HWP/PDF 본문을 포함하지 않는다. 은 라벨과 합성 데이터는 사용하지 않았다.
- 시험 공고 6건은 학습에서 제외됐고 공고 ID 중복은 0. 최종 `train_all` 실행에는 별도 검증셋이 없다. 6건 시험셋은 이미 반복 사용돼 독립적인 최종 시험 근거로 부족하다.
- 학습 데이터 SHA-256 `8c5d83c8397281096abaf4151a8f143837bc731b5327d7acbe50247f2dc4cb85`. chat template 적용 최대 1102토큰, 평균 506토큰, 2048토큰 초과 0건.
- 데이터의 정답 파일과 SFT 버전은 일치한다. 다만 과거 원본 전체 스냅샷 해시 불일치는 미해결이다. [평가 데이터 점검 기록](EVALUATION_정답_스냅샷_점검_20261208.md)

## 설정 및 재현 정보

- 베이스: `Qwen/Qwen3.5-9B`; 학습 시 캐시에 관찰된 리비전 `c202236235762e1c871ad0ccb60c8ee5ba337b9a`.
- 4비트 NF4 double quantization, BF16 연산, LoRA r=16·alpha=32·dropout=0.05·`all-linear`. Batch 1, gradient accumulation 4, learning rate 2e-4, cosine schedule, warmup 10%, seed 20261129, completion-only loss, gradient checkpointing.
- 이전 베이스라인과 서비스 설정에 맞춰 chat template의 thinking을 비활성화해 학습했다. 추론 시에도 `enable_thinking=false`를 명시해야 한다.
- Python 3.12.3, PyTorch 2.9.0+cu128, Transformers 5.22.2, PEFT 0.22.0, TRL 1.19.0, bitsandbytes 0.50.2, accelerate 1.16.0, datasets 5.2.0.
- RunPod 실행 스크립트 `/workspace/jiwongak-qlora-20261211/run_train_final.sh`, PID 기록 `train-final.pid`, 로그 `train-final.log`, 종료 코드 `train-final.exit`. SSH 단절은 `nohup`으로 견디지만 Pod 중지나 종료는 견디지 못한다.
- 첫 실행은 Transformers 버전의 `warmup_ratio` 호환성 오류로 실패했다. 두 번째 실행은 완료했지만 프롬프트 경계 경고가 있었으므로 최종 결과로 채택하지 않았다. 최종 실행은 thinking 비활성화 후 경계 경고 없이 완료했다. 최적화 커널 미설치로 PyTorch 대체 구현을 사용했다.
- 학습 스크립트 회귀 테스트 8건 통과. 전체 tools 테스트는 466건 중 실패 1·오류 2·건너뜀 6: `langgraph`·`jwt` 미설치 오류와 은 라벨 파일 CRLF/LF 바이트 비교 실패가 남았다. 이들은 이번 학습의 완료 여부와 별개로 해결해야 한다.

## 다음 확인

1. 같은 베이스·프롬프트와 사람 검수한 별도 평가셋에서 베이스와 어댑터의 조건 추출 F1, 제외 조건 누락, 기준일 오류, JSON 형식을 비교한다.
2. A5000 vLLM의 어댑터 로딩은 확인했다. thinking 비활성 상태의 실제 서비스 설명 응답과 동시 요청 지연·VRAM은 별도로 측정한다.
3. 외부 공유 전 데이터 및 모델 공개 조건을 확인하고 필요하면 Git 외의 영속 저장소에 어댑터와 매니페스트를 백업한다.
