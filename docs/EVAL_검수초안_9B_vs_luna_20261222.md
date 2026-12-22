# 검수 초안: 파인튜닝 9B vs gpt-6-luna (2026-12-22, 진행 중)

결정(2026-12-22, 팀장): 사람 셋이 모집 중 공고 1,000개 넘게 본문 검수를 하기는 어렵다. 그래서 **모델이 검수 초안을 쓰고 사람은 표본만 검수해 정확도를 잰다.** 같은 과제를 직접 파인튜닝해 자체 호스팅한 9B와 상용 API(gpt-6-luna)로 돌려 비교한다(포트폴리오 기록).

## 1. 왜 필요한가
- 자동 검수(DESIGN_자동검수_20261218)는 9B·규칙 후보가 같고 해석이 갈리지 않는 조건만 자동 확인한다. 2026-12-22 운영 큐의 모집 중 미검수 1,134공고 중 **GREEN 12 · YELLOW 222 · RED 844** · 판정 조건 없음 56
- RED는 '또는·예외·우대'처럼 조건 사이 논리를 정해야 하는 공고다. 지금 검수기는 논리를 판단하지 않는다
- 임시 통과(label 모드)는 끄든 켜든 합성 프로필 5개에서 바뀌는 공고가 0건이다(운영 컨테이너 `measure_provisional_impact.py --as-of 2026-12-22`). 사람 검수 완료는 5건 그대로(마지막 12-09)

## 2. 방법 (`tools/review_draft.py`)
- 대상: 운영 검수 큐에서 모집 중 · 미검수 · RED 844공고(원문 1,748,637자, 기업마당 789 · K-Startup 55). `export`로 읽기만 한다
- 과제(두 모델 같은 시스템 지시 · 같은 JSON 스키마): 조건(자격 · 제외 · 우대, 속성 · 연산자 · 값 · 근거 원문 · 강도), 자격 조건 사이 논리(AND/OR 묶음), 공고 전체 확인 여부, 사람이 볼 점, 신뢰도
- gpt-6-luna: 공고 원문 전체를 한 번에, 구조화 출력(strict), 추론 강도 medium
- 9B(qwen35-v3-r16, 운영 RunPod A5000 vLLM): 서버 최대 길이 4,096토큰이라 원문을 900자 조각으로 나눠 보내고 조각 논리를 AND로 잇는다. **조각을 넘는 '또는'은 못 본다.** 9B는 조건 추출로만 학습했고 논리 판단은 학습하지 않았다
- 초안은 판정에 쓰지 않는다. 로컬(`data/reviews/requirements/drafts/`, git 제외)에만 쓰고 상태는 DRAFT. Supabase · 엔진에 넣지 않는다
- 근거 원문을 원문에서 찾지 못한 조건은 버리고 그 공고는 '전체 확인' 아님으로 둔다

## 3. 시범 결과(표본 앞 10공고)

| | gpt-6-luna | 파인튜닝 9B |
|---|---|---|
| 처리 | 10/10 | 10/10 |
| 호출 | 10 | 47(조각) |
| 걸린 시간(병렬) | 50초(5개 동시) | 477초(4개 동시) |
| 토큰 | 입력 30,622 · 출력 39,132(그중 추론 15,111) | 입력 40,305 · 출력 37,164 |
| 비용 | $0.0226 | 추가 0원(운영 Pod) |
| 잘린 답 | 0 | 1(완성된 조건만 살림) |

- 첫 9B 시범은 1,500자 조각에서 답이 출력 한도(1,800토큰)에 잘려 31번 중 10번 해석에 실패했다. 조각 900자 · 한도 2,400토큰 · 잘린 답 살리기로 고친 뒤 위 결과
- 표본 50공고 luna: 입력 103,517 · 출력 168,632(추론 80,581), **$0.0947**, 156초 → 844공고면 약 **$1.6**
- 9B 844공고 전체는 2026-12-22 02:20(KST)부터 6개 동시로 진행 중(결과는 4절에 덧붙인다)

## 4. 전체 실행
- 9B 844공고 끝(2026-12-22 02:30~05:01 KST, 6개 동시). 실제 걸린 시간 약 2시간 30분(첫 실행 약 25분 + 이어 하기 2시간 5분). 예상(4~6시간)보다 빨랐다
  - 호출 2,533번(조각), 입력 2,077,173 / 출력 1,634,104 토큰, API 비용 없음(RunPod 시간만)
  - 출력 한도에서 잘림 62번(살린 조건은 남김), 해석 실패 11번, 공고 단위 오류 0
  - 148공고째에 서버가 응답 없이 연결을 끊어 한 번 멈췄다. 끊김도 재시도하고 한 공고 실패가 전체를 멈추지 않게 고친 뒤 이어서 돌렸다(#459 둘째 커밋)

| | 9B 전체 844 | 9B 표본 50 | luna 표본 50 |
|---|---|---|---|
| 조건 수(공고당 평균) | 16,867 (20.0) | 1,089 (21.8) | 729 (14.6) |
| 원문 위치를 못 찾은 조건 | 1,283 (7.6%) | 44 (4.0%) | 58 (8.0%) |
| '전부 봤다'로 표시 | 435 | 27 | 19 |
| 논리 트리 있음 | 729 | 46 | 48 |
| 자신감 high/medium/low | 588/83/173 | 36/4/10 | 6/42/2 |

- 아직 정답지가 없어 어느 쪽이 맞는지는 말할 수 없다. 9B가 조건을 더 많이 내는 것이 놓침이 적어서인지 중복·과잉 추출인지는 5절 검수 뒤 `score`로 본다
- 9B의 '전부 봤다'·자신감은 900자 조각마다 따로 낸 값을 합친 것이라 공고 전체에 대한 판단이 아니다. 자신감을 대부분 high로 내는 점도 그대로 믿기 어렵다
- gpt-6-luna 844공고 끝(2026-12-22 팀장 확인 뒤 실행, 08:40~09:13 KST, 8개 동시, reasoning effort medium). 남은 794공고 31분, 공고 단위 오류 0
  - 호출 844번(공고당 1번), 입력 1,784,189 / 출력 2,717,215 토큰(그중 추론 1,367,557), 캐시 2,045
  - **비용 $1.5368**(표본 50 $0.0947 포함). 사전 추정 약 $1.6과 맞음

| | 9B 전체 844 | luna 전체 844 |
|---|---|---|
| 걸린 시간 | 약 2시간 30분 | 약 34분(표본 포함 합산) |
| API 비용 | 0 (RunPod 시간) | $1.54 |
| 조건 수(공고당 평균) | 16,867 (20.0) | 11,577 (13.7) |
| 원문 위치를 못 찾은 조건 | 1,283 (7.6%) | 680 (5.9%) |
| '전부 봤다'로 표시 | 435 | 346 |
| 논리 트리 있음 | 729 | 831 |
| 자신감 high/medium/low | 588/83/173 | 104/728/12 |

- luna는 공고 전체를 한 번에 보므로 논리 트리가 거의 모든 공고(831/844)에 있다. 9B는 조각마다 따로 보아 조각 사이 '또는'을 못 잇는다
- 정답지 비교는 5절 사람 검수 뒤 `score`로 한다

## 5. 사람 표본 검수(정답지)
- 표본 50공고: 출처 × 원문 길이(세 구간) 층화, seed 20261222, 2만 자 넘는 공고는 사람 몫이 길어 표본에서 뺐다(전체 실행에는 들어감). 원문 합계 98,647자
- 검수자 셋이 원문 분량이 비슷하게(각 약 3.3만 자) 나눈다. 평소처럼 관리자 검수 화면에서 검수 완료(VERIFIED)로 저장한다. **모델 초안을 보지 않고** 검수한다(초안을 보면 정답지가 초안 쪽으로 기운다)
- 목록: 아래 표의 '검수 열기' 링크. 관리자 계정으로 로그인해야 열린다
- 채점: `python -m tools.review_draft score` — 검수 완료된 표본 공고만 읽어, 조건 정밀도 · 재현율(근거 위치 겹침 + 같은 종류 · 속성 묶음, 엄격은 연산자 · 값까지), 논리 일치율(정답 조건 기준으로 정규화한 트리), 전체 확인 일치율과 '모델은 다 찾았다는데 사람은 아니라는' 과대 주장 수

## 6. 받아들이는 기준(제안, 팀장 결정)
- 엄격 정밀도와 논리 일치율이 높은 종류만 자동 확인으로 받아들이고, 나머지는 초안을 채워 둔 채 사람이 확인한다
- '신청 가능'을 풀지는 전체 확인 과대 주장 0건일 때만 따로 정한다

### 검수자 A

| # | 공고 | 제목 | 원문 글자 | 검수 화면 |
|---|---|---|---|---|
| 1 | BIZINFO:PBLN_000000000126282 | [부산] 국내전시회 개별참가 지원사업 공고(뿌리산업 고도화를 위한 BIZ 플랫폼 구축사업) | 287 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000126282) |
| 2 | BIZINFO:PBLN_000000000128404 | 2027년 1차 국가신약개발사업 신규지원 대상과제 통합 공고 | 17,673 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128404) |
| 3 | BIZINFO:PBLN_000000000127466 | 2026년 서천 해양 블루바이오 신소재 기반 예비창업자 지원 프로그램 상시 모집 공고 | 948 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000127466) |
| 4 | BIZINFO:PBLN_000000000117918 | [경기] 안양시 2026년 소상공인 이자차액 보전금 지원계획 공고 | 428 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117918) |
| 5 | BIZINFO:PBLN_000000000121175 | 2026년 스타트업 법률지원사업 참여기업 모집 수정 공고 | 1,182 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000121175) |
| 6 | BIZINFO:PBLN_000000000119261 | [경북] 칠곡군 2026년 해외지사화(해외마케팅) 및 공동물류센터 지원사업 참여기업 모집 공고 | 673 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119261) |
| 7 | BIZINFO:PBLN_000000000124849 | [부산] 2026년 원부자재 공동구매 지원사업 신청기업 모집 공고 | 567 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000124849) |
| 8 | BIZINFO:PBLN_000000000128199 | [전북] 김제시 2026년 착한가격업소 신규 지정 모집 공고 | 520 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128199) |
| 9 | BIZINFO:PBLN_000000000127575 | [강원] 2026년 3차 사회연대경제 청년 일경험 시범사업 참여기업 모집 공고 | 2,645 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000127575) |
| 10 | BIZINFO:PBLN_000000000119212 | [제주] 2026년 청정임산물 생산기반 지원사업 재공고 | 147 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119212) |
| 11 | BIZINFO:PBLN_000000000117283 | [경남] 거제시 2026년 저신용 소상공인 이차보전 지원사업 계획 공고 | 1,955 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117283) |
| 12 | KSTARTUP:176497 | 『글로벌 교류·투자유치 지원사업』2026년 자율형 프로그램 참가 기업 모집 정정 공고 | 92 | [검수 열기](https://www.jiwongak.site/admin/reviews/KSTARTUP%3A176497) |
| 13 | BIZINFO:PBLN_000000000123915 | [서울] 2026년 중소기업 워라밸 포인트제 적립 운영 공고(인증서 유효기간만료 및 포인트 추가 적립) | 142 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000123915) |
| 14 | BIZINFO:PBLN_000000000118210 | 2026년 리스크안전망 구축 지원업체 모집 공고 | 1,424 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000118210) |
| 15 | KSTARTUP:176129 | 2026년 기업인력애로센터 활용 취업지원 사업 구인기업 및 구직자 모집 공고 | 41 | [검수 열기](https://www.jiwongak.site/admin/reviews/KSTARTUP%3A176129) |
| 16 | BIZINFO:PBLN_000000000121614 | [광주] 2026년 스마트공장 지원계획 공고 | 4,154 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000121614) |

### 검수자 B

| # | 공고 | 제목 | 원문 글자 | 검수 화면 |
|---|---|---|---|---|
| 1 | BIZINFO:PBLN_000000000117059 | 2026년 고용창출장려금 및 고용안정장려금 사업 공고 | 11,317 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117059) |
| 2 | BIZINFO:PBLN_000000000118093 | [서울] 서초구 2026년 시중은행 협력자금 대출이자 지원 계획 공고 | 137 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000118093) |
| 3 | BIZINFO:PBLN_000000000128224 | 2026년 울산 남구 청년창업점포 지원사업 참여자 모집 공고 | 1,374 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128224) |
| 4 | BIZINFO:PBLN_000000000128272 | [전남광주] 광산구 2026년 임차 소상공인 카드수수료 지원사업 공고 | 778 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128272) |
| 5 | BIZINFO:PBLN_000000000119064 | 2026년 자동차용 반도체 기능안전ㆍ신뢰성 산업혁신기반구축사업 기업지원 모집 공고 | 778 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119064) |
| 6 | BIZINFO:PBLN_000000000122906 | [부산ㆍ울산ㆍ경남] 2026년 부ㆍ울ㆍ경 3T(Together Towards Tomorrow) 협력 파트너십 참여기업 모집 공고 | 7,647 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000122906) |
| 7 | KSTARTUP:177113 | 경남 수도권 투자유치 거점센터 (G-Space@TIPS) 2026 G-Demoday&G-Mentoring day | 239 | [검수 열기](https://www.jiwongak.site/admin/reviews/KSTARTUP%3A177113) |
| 8 | BIZINFO:PBLN_000000000125410 | [강원] 양양군 2026년 2차 소상공인 특례보증 지원사업 공고 | 556 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000125410) |
| 9 | BIZINFO:PBLN_000000000117602 | [강원] 춘천시 2026년 중소기업육성자금 지원계획 공고 | 1,502 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117602) |
| 10 | BIZINFO:PBLN_000000000119436 | [충북] 2026년 국제특송(EMS) 해외물류비 지원사업 참여기업 모집 공고 | 2,585 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119436) |
| 11 | BIZINFO:PBLN_000000000118054 | 2026년 중소벤처기업부 숙련기능인력(E-7-4) 전환추천 공고 | 1,083 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000118054) |
| 12 | BIZINFO:PBLN_000000000128400 | [경남] 2027년 키르키즈스탄 메디엑스포 참가 업체 모집 공고 | 67 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128400) |
| 13 | BIZINFO:PBLN_000000000128368 | 2027년 서비스 BM 해외진출 지원사업 참가기업 모집 공고 | 3,633 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128368) |
| 14 | BIZINFO:PBLN_000000000122442 | [울산] 2026년 기술이전지원사업 기술코칭프로그램 참여기업 모집 공고 | 414 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000122442) |
| 15 | BIZINFO:PBLN_000000000123385 | [부산] 2026년 노동권익센터 동네방네 노무사 사업 참여사업장 모집 공고 | 78 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000123385) |
| 16 | BIZINFO:PBLN_000000000118912 | [경기] 화성시 2026년 동탄 소공인복합지원센터 인프라 지원사업(장비ㆍ시설) 모집공고 | 192 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000118912) |
| 17 | BIZINFO:PBLN_000000000117358 | [경기] 김포시 2026년 우수제품 판매전 E-커머스 입점기업 모집 공고 | 511 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117358) |

### 검수자 C

| # | 공고 | 제목 | 원문 글자 | 검수 화면 |
|---|---|---|---|---|
| 1 | BIZINFO:PBLN_000000000124300 | AIoT융합부품 성능검증시스템 고도화사업 수혜기업모집 수시 공고 | 370 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000124300) |
| 2 | BIZINFO:PBLN_000000000119240 | [울산] 2026년 고용노동부 청년일자리도약장려금사업 참여기업 모집 공고 | 703 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119240) |
| 3 | BIZINFO:PBLN_000000000121195 | [충북] 2026년 청년일자리도약장려금 사업 참여기업 모집 공고 | 74 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000121195) |
| 4 | KSTARTUP:179976 | (상시) 한전KDN 서울본부 창업지원공간 'KDN 이음밸리' 입주기업 모집 | 484 | [검수 열기](https://www.jiwongak.site/admin/reviews/KSTARTUP%3A179976) |
| 5 | BIZINFO:PBLN_000000000119239 | 2026년 한국산업은행 온렌딩 대출 제도 안내 | 3,256 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119239) |
| 6 | BIZINFO:PBLN_000000000117891 | [충북] 2026년 청년일자리도약장려금 사업 참여기업 모집 공고 | 630 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117891) |
| 7 | BIZINFO:PBLN_000000000121214 | [광주ㆍ전북ㆍ전남] 2026년 광주ㆍ호남권 거점기업 육성 금융지원 공고 | 808 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000121214) |
| 8 | BIZINFO:PBLN_000000000119589 | [제주] 2026년 해외 수출물류 네트워크 지원사업 참가업체 모집 공고 | 417 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000119589) |
| 9 | BIZINFO:PBLN_000000000128420 | 2026년 스타트업 법률 및 규제애로 해소 유공 포상 후보자 모집 공고 | 8,331 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128420) |
| 10 | BIZINFO:PBLN_000000000117664 | [제주] 2026년 수출보험료 지원 사업 참여기업 모집 공고 | 39 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117664) |
| 11 | BIZINFO:PBLN_000000000123003 | [인천] 2026년 수산물 전시회 및 박람회 참가지원 사업 공고 | 142 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000123003) |
| 12 | BIZINFO:PBLN_000000000117964 | [경기] 수원시 2026년 소상공인 특례보증 및 수수료 지원 계획 공고 | 1,342 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117964) |
| 13 | BIZINFO:PBLN_000000000128245 | 2026년 영광 관광 활성화를 위한 단체관광객 유치 인센티브 지원사업 재공고 | 1,649 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000128245) |
| 14 | BIZINFO:PBLN_000000000118006 | 2026년 스마트공장 수준확인 사업 공고 | 1,467 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000118006) |
| 15 | BIZINFO:PBLN_000000000117491 | 2026년 완주군 단체관광객 유치 인센티브 지원사업 공고 | 8,151 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117491) |
| 16 | BIZINFO:PBLN_000000000117668 | [인천] 2026년 기술거래촉진네트워크사업(인천기술전환플랫폼) 기술이전 및 기술수요조사서 신청 공고 | 95 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000117668) |
| 17 | BIZINFO:PBLN_000000000116943 | 2026년 중소기업 기술개발 지원사업 통합 공고 | 4,920 | [검수 열기](https://www.jiwongak.site/admin/reviews/BIZINFO%3APBLN_000000000116943) |
