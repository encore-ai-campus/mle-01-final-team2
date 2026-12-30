"""공고에 적힌 업종 이름. 공고 모아 보기(api/services/industry_board.py), 챗봇 추천 순서(engine.query의 fit_first), 자동 판정(tools/auto_table.py의 업종 모름)이 같이 쓴다."""
from __future__ import annotations

import os
import re
from functools import lru_cache

# 열쇠 → (화면 이름, 제목에서 찾는 말). '물류비 지원'·'작업환경 개선'·'디자인 지원'처럼 업종이 아닌 말이 많은 낱말은 넣지 않는다
INDUSTRIES: dict[str, tuple[str, re.Pattern]] = {k: (label, re.compile(rx, re.I)) for k, label, rx in (
    ("manufacturing", "제조업", r"(?<!경)제조(?!물)|뿌리\s*(?:기업|산업|기술)|스마트\s*공장|소공인"),
    ("ict", "정보통신·소프트웨어", r"정보통신|소프트웨어|(?<![A-Z])(?:SW|ICT|SaaS)(?![A-Z])|인공지능\s*(?:기업|산업)|AI\s*(?:기업|산업|스타트업)|정보보호|공간정보"),
    ("content", "콘텐츠·게임·영상", r"콘텐츠|게임|영상물|영상\s*(?:산업|기업)|웹툰|애니메이션|출판"),
    ("tourism", "관광·숙박", r"관광|여행사|숙박"),
    ("bio", "바이오·의료", r"바이오|의료기기|치과|제약|헬스케어|의약품"),
    ("food", "농림수산·식품", r"농업|농식품|농산|식품|수산|축산|임업|농가|어업|농기자재|농촌|농자재|푸드"),
    ("restaurant", "음식점·외식", r"음식점|외식|식품접객"),
    ("retail", "도소매·전통시장", r"전통시장|상점가|도소매|유통업|골목상권|골목형상점"),
    ("beauty", "섬유·패션·뷰티", r"섬유|패션|의류|봉제|화장품|뷰티|미용"),
    ("construction", "건설·건축", r"건설|건축"),
    ("energy", "에너지·환경산업", r"에너지(?!\s*바우처)|탄소|녹색|환경산업|순환경제|신재생|수처리|물산업|물기술|폐기물"),
    ("mobility", "자동차·모빌리티", r"자동차|모빌리티|미래차|전기차|친환경차"),
    ("electronics", "반도체·전자", r"반도체|디스플레이|전자부품|전기전자|이차전지|배터리"),
)}

# 업종을 정해 받는 말이 아닌 문장: 빼는 업종, 우대하는 업종, 여러 업종을 예로 든 것
_NOT_LIMIT = re.compile(r"제외|불가|우대|가점|우선|이외|아닌|무관")
_MANY = 3  # 한 문장에 업종이 이만큼 나오면 예시로 든 것으로 본다


# 조건 문구가 업종을 정한 것인지(판정용). 위 이름이 없어도 '~업을 영위하는', '표준산업분류', '주력산업'처럼 업종을 가리키면 업종 조건이다
_KIND = re.compile(r"(?<!기)(?<!사)업(?:종)?\s*(?:을|를)?\s*(?:주된\s*사업으로\s*)?(?:영위|종사|경영)|(?:표준\s*)?산업\s*분류|KSIC|(?:주력|전략|주요|대상|해당|특화)\s*(?:산업|업종)|(?:산업|업종)[」』”]?\s*(?:에\s*해당|분야|관련|영위|코드)|지원\s*가능\s*업종", re.I)
_NOT_KIND = re.compile(r"제외|불가|우대|가점|우선|이외|아닌|무관|(?:(?<![가-힣])전|全|모든)\s*(?:업종|(?:산업\s*)?분야|산업(?!용|단지|기술))|업종별|동일\s*업종|업종\s*(?:제한\s*없|전환|변경)|에너지\s*(?:사용량|법)|녹색(?:채권|분류)|제조된|폐기물을?\s?배출|현장\s?진단이\s?가능|물품\s*및\s*소프트웨어")
# 한국표준산업분류 대분류 글자와 중분류 앞자리. 사용자가 넣은 업종 코드가 문구의 업종에 드는지만 본다
_KSIC = {"manufacturing": ("C", range(10, 35)), "ict": ("J", range(58, 64)), "construction": ("F", range(41, 43)),
         "retail": ("G", range(45, 48)), "restaurant": ("I", range(56, 57)), "food": ("A", [*range(1, 4), 10, 11])}

_MAKER_ALONE = re.compile(r"(?:^|[,·ㆍ/('‘“\"]|또는|및|이나)\s*제조업")


# ---------- 이름 목록에 없는 업종 ----------
# 업종 이름은 끝이 없지만 업종이 아닌 꾸밈말(중소, 수출, 참여, 우수 ...)은 종류가 정해져 있다. 그래서 '○○ 기업', '○○업'의 ○○에서 꾸밈말을 걷어 내고 남는 이름이 있으면 업종으로 본다.
# 잘못 잡으면 확인 필요가 하나 늘 뿐이지만, 놓치면 신청할 수 없는 기업에 '기본 조건 충족'이라고 답한다(2026-12-28).
_AGENCY = re.compile(r"[가-힣A-Za-z]*(?:진흥원|재단|협회|연구원|연구소|공단|센터|테크노파크|대학교?|위원회|은행|진흥회|정보원|감독원|산업단지|산단)")  # 기관·시설 이름 속의 낱말은 업종이 아니다
_PLAIN = "|".join(sorted((
    "중소 중견 소상공인 소공인 중소벤처 벤처 창업 창업자 초기 예비 신규 기창업 재창업 청년 여성 장애인 시니어 중장년 개인 법인 영리 비영리 민간 공공 공기 지방 사회적 사회연대 경제 마을 자활 협동조합 조합 소셜벤처 소셜 창조 가업 승계 상장 비상장 상법 "
    "국내 국외 국내외 해외 외국 외국인 글로벌 한국 전국 지역 관내 도내 시내 구내 군내 관외 타지역 수도권 비수도권 소재 소재지 본사 지점 지사 공장 사업장 현지 단지 단지외 입주 이전 유치 유턴 복귀 진출 기초지자체 지자체 기관 단체 "
    "서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주 "
    "수출 수입 수출입 내수 직수출 간접 초보 첫걸음 유망 우수 강소 명품 선도 혁신 혁신형 기술 핵심 디지털 스마트 스케일업 스타트업 스타 성장 후보 사다리 대표 앵커 유니콘 이노비즈 메인비즈 경영 품질 일자리 창출 친화 가족친화 여성친화 일촌 고용 채용 구인 구직 휴직 유지 안정 우선 대상 안전 보건 근로시간 단축 노사 상생 "
    "참여 참가 신청 지원 수혜 선정 미선정 추천 지정 인증 확인 승인 등록 미등록 신고 인가 허가 가입 회원 협약 협력 파트너 발굴 육성 졸업 완료 수행 주관 공동 컨소시엄 운영 영업 수요 공급 도입 실증 매칭 투자 매도 매수 매입 매각 매출 무매출 인수 합병 구매 판매 발주 수주 납품 원청 도급 하도급 거래 입점 전시 출품 수상 대행 체결 충족 취득 획득 이수 발급 발송 제출 달성 출연 추진 종사 배출 수진 "
    "피해 재해 재난 위기 직면 구조개선 정상화 재도전 재기 통상변화 대응 전환 신산업 미래 전략 주력 유관 연관 관련 전 후방 전후방 해당 일반 모든 개별 기타 전문 자체 당해 동일 각 상기 다음 아래 이하 이상 이내 미만 초과 위 현재 기준 희망 이용 활용 보유 소유 공유 면제 제외 경과 미경과 발생 기술개발 연구개발 연구 개발 연구조합 "
    "제품 상품 물품 품목 서비스 시제품 생산 아이템 브랜드 특허 지식재산 지식재산권 기반 사업화 사업 사업자 사업자등록 기업 업체 단계 다수 과제 경우 채권 변제 대위변제 면책 신용 저신용 신용회복 회복 상환 성실 종속 지배 특화 무점포 처음 영문 고용보험 산재보험 산업재해 이들 "
    "IP ESG 탄소중립 AI DX AX B2B B2G POOL PRIDE HACCP GMP 인력 양성 교육 훈련 컨설팅 상담 멘토링 융자 보증 대출 감소 증가 급감 또는 혹은 및 등 중 내 외 의 인 형 별 간 소 대 상 업종 분야 산업 실라리안 백년 백년가게 장수 조달 수의계약 종합 단독 신생 기존 원 자 모 타 본 주 비 신 여러 복수 상위 후속 친 우선지원 매장 국방혁신 화 가능 취급 면세 주식회사 풍수해 내용 융합 성장동력 유망산업 지식기반 창업분야 신성장 신성장동력 육성 지역특화 특구 규제 혁신성장 과학기술 재하도급 대규모 임대 공기업 법인사 전액 주식 준비 범위 소속 간사 후 이종 동종 요건 직속 수익 공공연"
).split(), key=len, reverse=True))
_ONLY_PLAIN = re.compile(rf"(?:{_PLAIN})+", re.I)
_PLACE = re.compile(r"[가-힣]{1,5}(?:특별자치도|특별시|광역시|시|군|구)$")
_ENDING = re.compile(r"(?:은|는|을|를|한|된|인|할|될|던|른|춘|친|난|진|린|않은|받은|높은|같은|많은|이며|이고|하며|하고|있고|없으며|이면|되면|으로|로서|에서|에게|까지|부터|이나|거나|우나|하나|다만|단|만|과|와|도|에|의|로|후|상|자가|지가|대해|용이)$")
_TRADE_UP = re.compile(r"([가-힣]*)업(?=$|[^가-힣]|종|자|(?:을|를|에|의|이|은|는|과|와|및|으로|이나|등|만)(?![가-힣]))")  # 여객운송업, 어업. '협력업체'의 업은 아래에서 본다
_NOT_UP = re.compile(r"(?:^|기|창|사|산|폐|휴|영|취|작|수|협|졸|개|실|가|자영|동|조|학|생|겸|전|종|분|잔|현|주|부|과|타|동종|이종|당해|해당|스타트|스케일|임대|무역|통신판매|첨단|관련|공장|중공|지정|지원|유망|기반|대상|제한|모든|타|동일|이전|기존|세부|주요|주력|전략|특화)$")
_SHOP = re.compile(r"조선소|양식장|농업인|농업법인|어업인|임업인|축산인|농가|농장|목장|공방|주유소|세탁소|미용실|이용원|병원|의원(?!회)|약국|호텔|펜션|식당|학원(?!생)|극장|공연장|서점|제과점|카페|(?:건설|제조|운송|물류|항공|방송|출판|제작|시공|통신|증권|보험|금융|해운)사(?![가-힣])|크리에이터|예술인|공예인|(?:학교|유치원|어린이집)$|전\s?[·ㆍ・․]?\s?후방\s?(?:연관|관련)?\s?(?:기업|산업|업체)")
_BEFORE = re.compile(r"((?:[가-힣A-Za-z&]+(?:\s?[·ㆍ・․/,]\s?|\s(?:및|또는)\s))*[가-힣A-Za-z&]+)\s?(?:(?:연관|관련|전문)\s?)?(?:기업|업체|업소|업종|사업자|회사|제조사|공급사|스타트업)(?!가?\s?정신|부설|은행|당|별|집단|규모)")
_SECTOR = re.compile(r"([가-힣A-Za-z&]+)\s?산업(?!\s?(?:단지|진흥|통상|안전|재산|재해|기술|은행|디자인|입지|용|현장|인력|기능|부(?![가-힣]?품)|집적|수요|협력|활동|체|혁신|구조|기계|표준|연수|융합|대학|훈장|위기|육성|발전|분류))|([가-힣A-Za-z&]+)\s?(?:관련\s?)?분야(?:의)?\s?(?:[가-힣]+\s?){0,2}(?:기업|업체|스타트업|사업자|$)|([가-힣A-Za-z&]+)\s?관련\s?(?:기업|업체|스타트업|사업을)")
_DOES = re.compile(r"([가-힣A-Za-z&]{2,})(?:\s?등)?(?:을|를)\s?(?:직접\s?)?(?:(?:제조|생산|가공|판매|유통|시공|재배|사육|양식|제작|취급|운송|설계|수리)[·ㆍ/,\s및]*)+(?:하는|하고\s?있는|중인)")


def _name_left(word: str) -> bool:
    """꾸밈말만으로 된 말이 아닌가. '국내', '우수참여'는 꾸밈말뿐이고 '주얼리', '조선기자재'에는 이름이 있다."""
    return len(word) > 1 and not (_ENDING.search(word) or _PLACE.match(word) or _ONLY_PLAIN.fullmatch(word))


def names_trade(word: str) -> bool:
    """업종이나 분야의 이름인가. '해당', '관련', '신청' 같은 꾸밈말뿐이면 아니다."""
    return bool(named(word)) or _name_left(word)


def open_to_all(text: str) -> bool:
    """업종을 가리지 않거나 빼는 업종을 말하는 문구인가."""
    return _NOT_KIND.search(text) is not None


def _unlisted(text: str) -> bool:
    """이름 목록(INDUSTRIES)에 없는 업종을 말하는 문구인가: '국내 주얼리 기업', '여객운송업', '조선기자재 업체', '떡을 판매하는 업체'."""
    if _SHOP.search(text) or any(not _NOT_UP.search(m[1]) for m in _TRADE_UP.finditer(text)):
        return True
    words = [w for m in _BEFORE.finditer(text) for w in re.split(r"\s?[·ㆍ・․/,]\s?|\s(?:및|또는)\s", m[1])]
    words += [m[1] or m[2] or m[3] for m in _SECTOR.finditer(text)]
    return any(map(_name_left, words)) or any(_name_left(m[1]) for m in _DOES.finditer(text))


def on() -> bool:
    """업종 조건을 판정에 쓰는가. 서버 .env에 INDUSTRY_UNKNOWN=basic이면 쓰지 않는다(2026-12-28 전의 판정)."""
    return os.environ.get("INDUSTRY_UNKNOWN", "").strip().lower() != "basic"


def required(quote: str | None) -> bool:
    """자격 조건 문구가 특정 업종의 기업만 받는다는 말인가(낱말 규칙)."""
    return on() and _limits(quote or "")


@lru_cache(maxsize=20000)  # 신청자마다 같은 문구를 다시 묻는다. 문구만 보고 정하므로 기억해 둔다
def _limits(quote: str) -> bool:
    text = _AGENCY.sub(" ", quote)
    return not _NOT_KIND.search(text) and bool(named(text) or _KIND.search(text) or _unlisted(text))


def fits(code: str | None, sectors: list[str] | None, quote: str) -> bool:
    """입력한 업종 코드나 업종 이름이 문구의 업종에 드는 것이 분명한가. 분명하지 않으면 False(확인 필요)."""
    asked = _asked(_AGENCY.sub(" ", quote))
    if named(" ".join(sectors or [])) & asked:
        return True
    m = re.match(r"\s*([A-Ua-u])?\s*(\d{2})?", str(code or ""))
    letter, two = (m[1] or "").upper(), int(m[2]) if m[2] else None
    return any(two in codes if two is not None else letter == big and key != "food"
               for key in asked if key in _KSIC for big, codes in [_KSIC[key]])


def _asked(quote: str) -> set[str]:
    """문구가 요구하는 업종. '식품 제조기업'의 제조는 식품을 꾸미는 말이라 제조업만 고른 회사에 맞지 않는다. '제조업, 건설업'처럼 나란히 적은 제조업은 센다."""
    found = named(quote)
    return found if len(found) == 1 or _MAKER_ALONE.search(quote) else found - {"manufacturing"}


def named(text: str | None) -> set[str]:
    return {k for k, (_, rx) in INDUSTRIES.items() if rx.search(text or "")}


def limited_to(title: str | None, conditions: list[str]) -> set[str]:
    """제목이나 확인할 조건 문장에 업종이 정해진 공고면 그 업종들. 추천 순서에만 쓴다(판정에는 쓰지 않는다)."""
    out: set[str] = set()
    for text in (title, *conditions):
        if text and not _NOT_LIMIT.search(text) and len(found := named(text)) < _MANY:
            out |= found
    return out
