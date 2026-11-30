# 슈퍼바이저 라우팅 평가셋 v1

질문(+화면 상황) → 슈퍼바이저가 실행할 하위 에이전트 순서가 맞는지 재는 평가셋이다. 도구: [`tools/eval_routing.py`](../../../../tools/eval_routing.py)

| 항목 | 내용 |
|---|---|
| 만든 날 | 2026-11-30 |
| 문항 | 90 (범위 안 83 · 잡담·범위 밖 7) |
| 유형 | 용어 뜻 11 · 공고 내용(일반) 11 · 공고 내용(공고 지목) 14 · 자격 판정(공고 지목) 11 · 판정+내용 6 · 공고 찾기 13 · 찾기+내용 8 · 조건 폼 채운 상태 6 · 용어 뜻+다른 질문 4 · 잡담·범위 밖 6 |
| 상황 | `notice`: 공고 지목(챗봇에서 공고 ID를 넣었거나 공고 상세에서 물음), `profile`: 조건 폼을 채움 |
| 정답 | `expected`: 에이전트 순서(`eligibility`·`notice_qa`·`definition`). `["none"]` = 어떤 에이전트도 부르지 않는 것이 맞음(현재 구조엔 없는 경로라 정확도에서 빼고 따로 센다) |
| 초안 | 슈퍼바이저 프롬프트(`ROUTE_SYSTEM`)의 정의를 따라 작성. 규칙 키워드에 없는 말투를 일부러 섞었다 |
| 사람 검수 | **전** (`cases_draft.jsonl`). 검수 엑셀 반영 뒤 `cases.jsonl`이 생기고 도구가 그것을 기본으로 쓴다 |

## 결과(규칙만, 모델 없음, 검수 전 초안 기준) `runs/rule.json`

| 지표 | 값 |
|---|---:|
| 정확도(순서까지 일치, 83문항) | 0.711 |
| 첫 에이전트 정확도 | 0.771 |
| 규칙이 직접 정한 비율 | 0.880 (나머지는 기본값 자격 판정) |

유형별: 자격 판정(공고 지목) 1.00 · 조건 폼 1.00 · 공고 찾기 0.92 · 찾기+내용 0.88 · 판정+내용 0.83 · 공고 내용(일반) 0.73 · 용어 뜻 0.64 · **공고 내용(공고 지목) 0.29** · 용어 뜻+다른 질문 0.00

틀린 곳

- **공고를 지목한 내용 질문 → 자격 판정(10/14).** 공고를 지목하면 규칙은 "내용 키워드가 없으면 자격 판정"으로 보낸다. "뭘 준비해야 돼?", "자부담 있어?", "이 공고 요약해줘", "몇 명 뽑아?"처럼 키워드에 없는 말투가 모두 여기에 걸린다. 공고 상세의 "이 공고에 질문하기"는 에이전트를 직접 지정해 라우팅을 거치지 않으므로, 이 문제는 **챗봇에서 공고 ID를 넣고 자동 모드로 물을 때** 생긴다.
- **용어 뜻 질문 말투.** "뜻 알려줘", "어떤 기업을 말해?", "몇 살까지를 말하는 거야?"를 못 잡는다(기본값 자격 판정). "중견기업은 매출이 얼마 이상?"은 '얼마' 때문에 공고 질의로 간다.
- **두 가지를 같이 묻는 질문.** 용어 뜻 + 판정/내용은 규칙으로 둘 다 계획하지 못한다(정의를 빠뜨림).
- **잡담·범위 밖은 모두 자격 판정으로 간다**("안녕", "오늘 날씨 어때?"). "선정될 확률"은 입력 차단이 막았다.
- "마감 안 된 공고만 보여줘"는 '마감' 때문에 공고 질의가 덧붙는다.

## 다시 돌리기

```powershell
uv run python tools/eval_routing.py run --out data/eval/routing/v1/runs/rule.json
$env:MODELS_CONFIG="config/models.eval_openai.yaml"
uv run python tools/eval_routing.py run --router --out data/eval/routing/v1/runs/rule_llm.json          # 애매한 것만 모델
uv run python tools/eval_routing.py run --router --llm-all --out data/eval/routing/v1/runs/llm_all.json  # 전부 모델
uv run --with openpyxl python tools/eval_routing.py sheet --xlsx <검수 엑셀>   # 검수 시트(정답 경로만 보임, 규칙 결과는 숨김)
uv run --with openpyxl python tools/eval_routing.py merge --xlsx <채운 엑셀>   # cases.jsonl 생성
```
