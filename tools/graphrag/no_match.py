"""질문 주제에 맞는 공고가 없을 때 '맞는 공고 없음'으로 답하기(부정 질의 거르기).

- 신호: BM25 덮음(`BM25.coverage`, 가장 좋은 청크가 질의 낱말을 얼마나 맞히나)과 벡터 유사도 1위(코사인)
- 규칙(하이브리드): 덮음 < 0.40 이고 벡터 1위 < 0.47이면 맞는 공고 없음. BM25만 쓸 때: 덮음 < 0.36
- 벡터 문턱 0.47은 2026-12-21 운영 임베딩(EmbeddingGemma 2 파인튜닝 ft-nat, 12-11 전환)으로 다시 잰 값이다. 예전 0.65는 OpenAI
  임베딩 때 값이라 ft-nat의 낮은 유사도 분포에서 "수출 처음 하는 서울 스타트업 … 추천해줘" 같은 대화체 질문(덮음이 낮음)을 막았다.
  개발 48개 질의만 보고 0.46~0.48(일반 0/40 막음, 부정 8/8 거름)의 가운데를 골랐고, 보류 24개는 그 뒤 한 번 쟀다
  (일반 0/12 막음, 부정 11/12 거름). 측정: docs/evaluation/EVAL_추천_맞는공고없음_문턱_ftnat_20261221.md. 사용자 요청(팀 검토 전)
- 문턱은 검색 평가셋 v1의 개발 질의 48개(일반 40·부정 8)만 보고 골랐고, 새로 만든 보류 질의 24개(일반 12·부정 12)로 한 번 쟀다
  (`python tools/retrieval_eval.py nomatch`). 질의 수가 적어 문턱 근처 질의는 바뀔 수 있다
- `SEARCH_NO_MATCH=off`면 끈다. 사용자 결정(2026-11-29, 팀 검토 전)
- 덮음은 질문의 '내용 낱말'로만 잰다(`core_query`): 부탁·서술 낱말(알려줘·있는·수), 지역명(서울에서), 끝 조사(예비창업자가)를 뺀다.
  대화체 질문("서울에서 예비창업자가 신청할 수 있는 지원사업 알려줘")이 군말 때문에 '맞는 공고 없음'이 되던 것을 막는다.
  내용 낱말이 하나도 안 남으면("지원사업 알려줘"처럼 너무 일반적) 막지 않는다. 사용자 결정(2026-12-02, 팀 검토 전)
- 남은 낱말이 모두 모든 공고에 통하는 말(내 조건·신청·지원금·마감일)이어도 주제가 없는 질문으로 본다(2026-12-24, 팀 검토 전).
  "내 조건으로 신청할 수 있는 지원사업 찾아줘"가 '내 조건으로 신청'이라는 주제로 읽혀 '맞는 공고 없음'이 되던 것을 막는다
"""
from __future__ import annotations

import os
import re

COV_MIN_HYBRID = 0.40
DENSE_MIN = 0.47  # 2026-12-21 ft-nat 임베딩 재측정(위 설명). 예전 OpenAI 임베딩 때 0.65
COV_MIN_BM25 = 0.36


_WORD = re.compile(r"[가-힣A-Za-z0-9]+")
_FILLER = {"알려줘", "알려주세요", "알려줄래", "알려줄래요", "찾아줘", "찾아주세요", "추천해줘", "추천해주세요", "보여줘", "보여주세요",
           "있는", "있을까", "있을까요", "있나요", "있어", "있어요", "있는지", "수", "할", "뭐", "뭐가", "뭐야", "어떤", "어떤게", "무엇",
           "무엇이", "받을", "받는", "받으려면", "좀", "내가", "제가", "우리", "저희", "가능한", "해당", "관련", "등", "지원사업", "지원사업은", "공고", "사업"}
_SIDO = ("서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|충청북|충청남|전라북|전라남|경상북|경상남"
         "|전남광주")
_REGION_WORD = re.compile(rf"^(?:{_SIDO})(?:특별자치시|특별자치도|특별시|광역시|통합특별시|도|시)?(?:에서|에|의|지역|권|소재|쪽)?$")
_VERB_END = re.compile(r"^(.{2,}?)(?:할|하는|할까|할까요|할래|해줘|해주세요|하려면|하고싶어|하고)$")
_PARTICLE = re.compile(r"^(.{3,}?)(?:에서|에게|으로|은|는|을|를|가)$")  # "이"·"의"는 낱말 끝(데모데이)과 헷갈려 뺀다


# 주제가 아니라 '나에게 맞는 것'이나 어느 공고에나 있는 항목을 가리키는 말. 이 말만 남으면 주제가 없는 질문이다
_NO_TOPIC = re.compile(
    r"^(?:(?:내|나|나의|나한테|나에게|저|저의|제|저한테|저에게|우리|저희|회사|기업|입력한|지금|현재)"
    r"|(?:조건|상황|자격|정보|프로필)(?:에|으로|로|에서|이|을|과|와)?|맞는|맞춰|맞춰서|맞게|되는|가능|신청|지원|혜택|목록|리스트|후보"
    r"|(?:지원금|지원금액|금액|마감|마감일|기한|기간|일정)(?:과|와|도|은|이|을)?|(?:사업|공고|지원사업|것|거|게|곳)(?:을|를|은|이|들|들을)?"
    r"|(?:업력|나이|만)(?:이|은|는)?|\d+(?:년|년차|개월|살|세|명)(?:인|된|이고|이면|이하|미만|이상)?"  # 신청자 조건을 말로 쓴 것
    r"|(?:찾|알려|보여|추천|골라)\S*)$")


def core_query(question: str) -> str:
    """덮음을 잴 질문의 내용 낱말(부탁·서술 낱말, 지역명, 끝 조사를 뺀다). 남는 게 없으면 빈 문자열."""
    out = []
    for w in _WORD.findall(question or ""):
        if w in _FILLER or _REGION_WORD.match(w):
            continue
        if m := _VERB_END.match(w):
            w = m.group(1)
        elif len(w) >= 4 and (m := _PARTICLE.match(w)):
            w = m.group(1)
        if w not in _FILLER:
            out.append(w)
    return "" if all(_NO_TOPIC.match(w) for w in out) else " ".join(out)


def coverage(bm25, question: str, allowed: set[str] | None = None) -> float | None:
    """내용 낱말로 잰 BM25 덮음. 내용 낱말이 없으면 None(막지 않는다)."""
    core = core_query(question)
    return bm25.coverage(core, allowed) if core else None


def enabled() -> bool:
    return os.environ.get("SEARCH_NO_MATCH", "on").lower() not in ("off", "0", "false")


def decide(coverage: float | None, dense_top1: float | None) -> bool:
    """True면 맞는 공고 없음. 덮음이 None(내용 낱말 없음)이면 막지 않는다."""
    if coverage is None:
        return False
    if dense_top1 is None:
        return coverage < COV_MIN_BM25
    return coverage < COV_MIN_HYBRID and dense_top1 < DENSE_MIN


def bm25_signals(bm25):
    """BM25만 있을 때의 신호 함수: (질문, 허용 공고) -> {coverage, dense_top1, no_match}."""
    def check(question: str, allowed: set[str] | None = None) -> dict:
        cov = coverage(bm25, question, allowed)
        return {"coverage": None if cov is None else round(cov, 4), "dense_top1": None, "no_match": decide(cov, None)}
    return check
