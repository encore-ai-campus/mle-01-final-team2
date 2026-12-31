"""공고 원문을 판정에 바로 쓰는 표로 읽어 네 구분을 낸다. 로컬 실험, 운영에서 부르지 않는다.

auto_basic은 자유롭게 적은 초안을 문구 규칙으로 다시 풀이한다. 여기서는 모델이 처음부터 정해진 표를 적는다.
- 신청 대상을 갈래(tracks)로 나눈다. 갈래 하나의 조건을 모두 갖추면 된다.
- 조건마다 지금 갖춰야 하는지(now), 앞으로의 일이나 희망인지, 뽑힌 뒤의 일인지, 형식 절차인지 모델이 구분한다. now만 판정에 쓴다.
코드는 근거 문구가 원문에 있는지 확인하고, 지역·숫자·유형 비교는 기존 규칙 엔진에 맡긴다.
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from tools import measure_auto_close as mc
from tools import review_draft as rd
from tools.auto_basic import clash
from tools.auto_regions import NO_LIMIT, title_regions
from tools.auto_review import _region
from tools.graphrag import evaluator as ev
from tools.graphrag import gold_bridge, industries, label_eval
from tools.requirement_review_queue import make_id

BAD, OK, BASIC, ASK, GUIDE = "미충족", "충족", "기본충족", "확인필요", "GUIDE"
WISH = "WISH"  # 앞으로의 일·희망. 판정을 막지 않지만, 확인한 조건이 하나도 없으면 이것만으로 '충족'이라 하지 않는다
TYPES = ["중소기업", "소기업", "소상공인", "중견기업", "대기업", "협동조합", "사회적협동조합", "소셜벤처기업"]
CERTS = sorted(ev.CERTIFICATION_CHOICES)
FIELD = {"region": "BUSINESS_LOCATION", "company_type": "BUSINESS_TYPE", "certification": "CERTIFICATION", "business_age_years": "BUSINESS_AGE",
         "representative_age": "REPRESENTATIVE_AGE", "employees": "EMPLOYEE_COUNT", "revenue_eok": "REVENUE", "pre_founder_only": "APPLICANT_TYPE"}
UNIT = {"business_age_years": "YEAR", "representative_age": "YEAR", "employees": "PERSON", "revenue_eok": "억원"}
SHORT = {"충청북도": "충북", "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남"}
KINDS = [*FIELD, "other"]
HOME = re.compile("주민등록|거주|주소")
TITLE_NOTE = "공고 제목의 지역이 사업장 지역과 다름. 지역 제한이 있는지 공고에서 확인"
TITLE_REGION = "공고 제목의 지역"  # 제목 지역 때문에 남은 확인 필요의 사유는 모두 이 말을 담는다
WHEN = ["now", "future_or_wish", "after_selection", "formality"]
LIVES = re.compile("주민등록|거주")
# '부산지역'·'울산지역'의 '산지'는 땅이 아니다(2026-12-30)
LAND = re.compile(r"농지|경작지|경지|과수원|어장|임야|산지(?!유통|역)")  # 사업장이 아니라 땅이 있어야 하는 곳
_WORKPLACE = re.compile("사업장|사업체|사업자|본사|본점|지사|지점|공장|연구소|사무소|소재지|기업|업체|법인")
_HQ, _SITE = r"(?:본사|본점|주사무소|주된 ?사업장|주사업장)", r"(?:공장|지사|지점|분점|연구소|사업장|사업소|영업소|사무소)"
# '본점이 도 외 지역이라도 지점이 도내면 인정', '본사를 두거나, 본사가 (서울 등)에 있으면서 도내에 공장이 있는': 본사가 다른 지역이어도 된다고 밝힌 공고
BRANCH = re.compile(rf"(?:{_HQ}[^.]{{0,30}}?(?:타|다른|외) ?(?:지역|시[·ㆍ]?도)[^.]{{0,20}}?(?:라도|어도|경우|위치한|소재한|있는|두고|있으면서)|(?:거나|또는|혹은),? ?{_HQ}[^.]{{0,60}}?있(?:으면서|더라도|어도))"
                    rf"[^.]{{0,60}}?{_SITE}(?![^.]{{0,25}}(?:제외|불가|불인정|수 없))")
BRANCH_NOTE = "본사가 다른 지역이어도 이 지역에 공장·지점·연구소 등이 있으면 신청할 수 있는 공고. 공고에서 확인"
# '사업자등록을 완료한 기업': 사업자등록이 없는 예비창업자는 안 된다. 부정·선택·앞으로의 일이 섞인 문구는 세지 않는다
REGISTERED = re.compile(r"사업자\s*등록(?:증|번호)?(?:을|이|를)?\s*(?:한\s|한$|완료(?:한|된|하고)|마친|필한|되어\s*있는|된\s|된$|하고|보유|발급받은)")
# '정상 영업 중인 사업자', '사업자등록증 사업장 소재지 모두 태백시', '사업자등록 후 매출발생 기업', '사업자등록번호와 고용보험관리번호를 가진'도 지금 사업자등록이 있어야 한다는 말이다(2026-12-30)
ACTIVE = re.compile(r"영업\s?(?:중(?:인|$)|활동을\s?하고\s?있는|행위를\s?하는)|사업자\s?등록증\s?(?:상의?\s?)?사업장\s?소재지|사업자\s?등록\s?후\s?매출\s?(?:이\s?)?발생|사업자\s?등록번호[^.]{0,20}가진")
NOT_ACTIVE = re.compile(r"않|없|미등록|폐업|전까지|예정|예비|또는|혹은")
NOT_REGISTERED = re.compile(r"않|없|미등록|폐업|전인|전까지|또는|혹은|거나|/|농업|고유번호|예정|가능|예비")
# 사업자등록을 했음을 짐작하게 하는 말(2026-12-29). 예비창업자를 탈락으로 확정하지 않고 확인 필요로 둔다: '국내기업(법인 또는 개인사업자)', '개인 및 법인사업자', '등록된 사업자', '사업자등록증 상 업태가 제조업인 기업', '사업자등록상 여수시에 본사가 소재한 기업', '유성구에 영업신고한', '성남시 소재 사업자'
HOLDS = re.compile(r"(?:법인|개인)\s?(?:사업자)?\s?(?:또는|및|,|/|·|ㆍ)\s?(?:개인|법인)\s?사업자|(?<!미)등록된\s?사업자|사업자\s?등록(?:증(?:명원?)?)?\s?(?:상의?|내)\s[^.]{0,20}(?:소재|업태|업종|주소)|사업자\s?등록증(?:이|을)?\s?(?:있어야|있는|소지|보유)|영업\s?신고(?:를|증을?)?\s?(?:한|필한|보유)|소재(?:한|의)?\s?사업자(?=$|[\s,.(로이가는은])(?!\s?등록)")
NOT_HOLDS = re.compile(r"않|없|미등록|폐업|전까지|농업|고유번호|예정|예비|(?:사업자|등록증|신고증?)\s?(?:또는|혹은|이거나)")
FOUNDER_OK = re.compile(r"예비\s*(?:창업|\(|초기|·)|창업\s*(?:예정|준비|희망)|창업을?\s*(?:희망|준비|하려|하고자)|등록\s*(?:예정|가능)")  # 공고 어디든 예비창업자를 말하면 규칙을 쓰지 않는다
REGISTERED_NOTE = "사업자등록을 마친 기업만 신청할 수 있어 예비창업자는 해당하지 않음"
HOLDS_NOTE = "사업자등록이 있는 기업을 대상으로 적은 공고. 예비창업자도 되는지 공고에서 확인"
# '고용보험 피보험자 20인 이상 기업', '제조업, 건설업 : 상시종업원 10인 미만 업체': 종류를 other로 읽었어도 직원 수 조건이다(2026-12-29). 문구 전체가 이 모양일 때만
# 앞에 '참여신청 직전 1년간 평균', '기준'이 붙어도 같다(2026-12-30)
HEADS = re.compile(r"(?P<trade>[^:：]{2,40}[:：]\s*)?(?:(?:사업\s?)?(?:참여\s?)?(?:신청\s?)?직전\s?\d+\s?(?:년|개월)간?\s?)?(?:월말\s?)?(?:기준\s?)?(?:월?평균\s?)?(?:고용보험\s?)?(?:상시\s?)?(?:피보험자|근로자|종업원|고용\s?인원)\s?수?(?:가|는|이)?\s*[:：]?\s*\[?(?P<n>\d[\d,]*)\s*(?:인|명)\s*(?P<op>이상|이하|이내|미만|초과)(?:인|의)?\]?\s*(?P<who>기업|업체|사업장|사업자)?")
# 기업이 아닌 신청자만 적은 갈래: '마을', '농업인단체', '「고등교육법」 제2조에 따른 학교', '부가가치세법상 사업자에 해당되지 않으나 …을 운영하는 자'(2026-12-29)
# 문구 전체가 이런 이름뿐일 때만 본다. '마을기업', '기업·공공기관'은 걸리지 않는다. 농업인·어업인은 사업을 하는 사람이라 넣지 않는다
_BODY = (r"(?:마을(?:회|공동체)?|(?:지역\s?)?주민(?:자치회|협의체|단체)?|(?:(?:농업인|어업인|농어업인|임업인|생산자|시민|주민|공익|비영리|민간)\s?)+단체|공공기관|지방\s?자치\s?단체|지자체"
         r"|(?:초|중|고|초중고)?등?학교|대학교?|(?:정부출연|국공립|공공)\s?연구기관)")
# '국내 협·단체 등 비영리법인'도 회사의 갈래가 아니다(사용자 결정 2026-12-30: 확인 필요)
NONPROFIT = re.compile(r"(?:국내\s?)?(?:(?:협회|협|단체|기관)\s?[·ㆍ,/]?\s?)*(?:등\s?)?비영리\s?(?:법인|단체|기관)(?:\s?등)?")
NOT_FIRM = re.compile(rf"(?:「[^」]+」\s*(?:제\d+조(?:의\d+)?(?:제\d+[항호])*)?[^,]{{0,8}}?(?:따른|의한|의)\s*)?{_BODY}(?:\s*(?:[,/·ㆍ]|및|또는)\s*{_BODY})*(?:\s?등)?")
# '생계형 1인 자영업자', '(1인 사업장) 홀로 사업을 운영': 직원을 두지 않은 사업자만 받는다(2026-12-30). '1인 창조기업'은 법에 정한 유형이라 넣지 않는다
SOLO = re.compile(r"(?<![\d~∼])1\s?인\s?(?:영세\s?)?(?:자영업자|소상공인|사업자|사업장)(?!\s?(?:포함|및|또는|·|,|당|\d))")
# '기업부설연구소 또는 연구개발전담부서를 보유한 중소기업': 이용자가 적는 인증 목록에 기업부설연구소가 있어 맞대 볼 수 있다(2026-12-30). 마감일 이전까지 갖추면 되거나 앞으로 세울 곳도 되거나 본사·공장과 나란히 적은 소재지 문구는 뺀다
LAB = re.compile(r"(?:기업부설\s?연구소|(?:연구개발|연구)\s?전담부서)(?:\s?인정서)?[^.]{0,20}?(?:보유|운영\s?중|인정받은|갖춘|갖추고)")
NOT_LAB = re.compile(r"이전에|까지|인\s?경우|예정|계획|희망|우대|가점|제외|않|없|공장|본사|지점|대학|연구기관")
# '- 신청분야 : 친환경 에너지, 모빌리티, 산업기계, 소비재': 자격 구역에 따로 적힌 분야. 표가 놓치면 원문에서 줍는다(2026-12-30). 업종 이름이 둘 이상일 때만 본다(전시 품목 목록을 줍지 않게). '기타·일반'까지 받는 목록은 업종을 가르지 않는다
AREA = re.compile(r"(?m)^[^\w\n]*((?:신청|모집)\s?(?:분야|업종)\s*[:：]\s*[^\n]{2,90})$")
OPEN_AREA = re.compile(r"기타|일반|전\s?분야|모든|제한\s?없|무관|종합|전반|교육|컨설팅|마케팅|과제|수요|협업")
ROUTE = re.compile(r"(?:통해서?|통하여|경유하여|거쳐)\s?[^.]{0,10}(?:신청|접수)")  # '별도의 자격 없음'처럼 누구나 되는 갈래는 걸리지 않는다
NOT_BUSINESS = re.compile(r"사업자(?:에|가|로)?\s?(?:해당(?:되|하)지|아니|아닌)")
SKIP = "SKIP"  # 판정에 아무 영향이 없는 조건
# '본사 또는 공장이 인천에 소재', '대구 소재(본사, 공장, 연구소 중 하나)': 나란히 적어 어느 하나만 그 지역에 있으면 되는 공고(사용자 결정 2026-12-28, 팀원 확인)
# '본사 및 공장'(둘 다)과 '본사 또는 주사무소'(같은 곳)는 걸리지 않는다. '본점 또는 주사업장'은 서로 다른 곳일 수 있어 걸린다(2026-12-29)
_OR = r"(?:\([^)]*\))?\s*\(?(?:또는|혹은|이나|나|[,/·ㆍ․‧・])\s*"
_ONE = rf"(?:(?:관내|도내|시내|기업부설|부설|제조|생산)\s?)*{_SITE}"
# 목록 바로 뒤가 '모두·각각·두 곳'이면 둘 다 필요하고, '이전·설립 예정'이면 지금 있는 곳이 아니다
_BOTH = r"\)?\s*(?:이|가|을|를)?\s*(?:\S{1,15}(?:에|내)\s*)?(?:모두|각각|전부|동시|둘\s?다|두\s?곳|양쪽)"
_LATER = r"(?:(?!소재|위치|있|둔|두고|보유)[^.]){0,25}?(?:이전|설립|신설)[^.]{0,10}?(?:예정|계획|희망|확약)"
EITHER = re.compile(
    rf"(?:{_HQ}(?:{_OR}(?:{_HQ}|{_ONE}))*?{_OR}{_ONE}|(?<!주)(?<!주된)(?<!주된 ){_ONE}(?:{_OR}{_ONE})*{_OR}{_HQ})(?!{_OR}(?:{_HQ}|{_ONE}))(?!{_BOTH})(?!{_LATER})"
    rf"|{_HQ}(?:와|과)\s*{_ONE}\s*중\s*(?:하나|한|1)(?!{_LATER})"  # 본사와 공장 중 1개 이상
    rf"|{_HQ}(?:\([^)]*\))?(?:을|를|이|가)\s[^.]{{2,30}}(?:또는|혹은|거나),?\s(?:\S{{1,10}}(?:에|내)\s)?{_ONE}(?!\s*(?:이|가)?\s*없)(?!{_LATER})"  # 서초구에 본점을 둔 기업 또는 서초구에 공장등록 된 업체
    rf"|{_HQ}{_OR}주된\s?사무소\s*\([^)]*{_SITE}"  # 본사 또는 주된 사무소(연구소, 공장 등)
    rf"|(?:(?:본사|본점|주사무소)(?:\([^)]*\))?{_OR}주(?:된\s?)?사업장|주(?:된\s?)?사업장(?:\([^)]*\))?{_OR}(?:본사|본점|주사무소))(?!{_BOTH})(?!{_LATER})")
# '공장이 도내 소재한 기업', '관내에 공장을 둔 제조업체': 본사가 아니라 공장·지점이 그 지역에 있어야 하는 공고(2026-12-29). '사업장'은 신청자가 적는 소재지라 넣지 않는다
PLANT = re.compile(rf"(?:공장(?!\s?(?:등록|장))|지사|지점|분점|영업소|연구소)(?:\([^)]*\))?(?:이|가|을|를)(?!\s*(?:없|아닌))(?!{_BOTH})(?!{_LATER})")
# '청주, 충주 지역내 소재한 … 건설현장': 회사가 아니라 공사 현장이 그 지역에 있어야 하는 공고(사용자 결정 2026-12-30)
BUILD_SITE = re.compile(r"(?:소재|위치)[^.]{0,40}?(?:건설|건축|공사|시공)\s?현장")
# '충청북도에 사업장을 둔 중소기업'은 그것만으로는 신청자의 소재지로 읽는다. 공고가 '도내 … 공장등록'도 요구하고 본사 이야기가 어디에도 없으면 공장이 있으면 되는 공고다(사용자 결정 2026-12-30)
WORKSITE = re.compile(r"사업장(?:을|이)\s?(?:둔|두고|있는|소재)")
LOCAL_PLANT = re.compile(r"(?:도내|관내|시내|군내|구내)(?:에)?\s[^.|]{0,15}?공장\s?등록(?!증?\s?(?:이|을)?\s?(?:없|안|되어\s?있지))(?![^.|\n]{0,25}(?:우대|가점))")
# '도내 소재 중소 제조 기업(공장등록도 인정)': 공장만 그 지역에 있어도 된다고 바로 옆에 적은 공고(2026-12-30)
PLANT_TOO = re.compile(r"공장\s?(?:등록|소재)?(?:지|증)?(?:도|만으로도)\s?(?:인정|가능|포함)")
# '* 본사, 지점, 공장 중 1개 이상의 주소가 사업자등록증상 충북으로 기재': 지역 문구에서 떨어진 곳에 적은 풀이. '중 하나'와 주소·소재가 함께 있을 때만 본다(2026-12-30)
ANY_ADDRESS = re.compile(rf"{_HQ}(?:{_OR}{_ONE})+\s*(?:등\s?)?중\s*(?:하나|한|1|어느|최소)[^.]{{0,20}}?(?:주소|소재)(?!지?\s?(?:증명|확인|서류))(?![^.]{{0,40}}(?:제외|불가|이전|예정))")
# '창녕군 관내에 공장등록이 되어있지 아니한 업체'를 제외한다고 적은 공고: 본사가 아니라 공장이 그 지역에 있어야 한다(2026-12-30)
NO_PLANT = re.compile(r"공장\s?등록(?:이|을)?\s?(?:되어\s?있지|되지|하지)\s?(?:아니|않)")
# '※ 사업장 소재지는 본점, 지점, 부설연구소, 공장 소재지 등 포함': 어디에 적혀 있든 소재지의 뜻을 풀이한 말이다(2026-12-30)
SITE_MEANS = re.compile(rf"사업장\s?(?:의\s?)?소재지(?:는|란|에는)[^.]{{0,60}}?{_SITE}[^.]{{0,20}}?포함")
# '본사, 공장, 연구소, 지사가 대구 지역 내 소재하고', '본사, 주사무소 또는 사업장, 공장 춘천시 소재 기업': 지역 문구에서 떨어져 있어도 같은 지역 이름이 있으면 그 풀이로 본다(2026-12-30)
SITES_IN = re.compile(rf"{_HQ}(?:{_OR}(?:{_HQ}|{_ONE}))*?{_OR}{_ONE}(?!{_OR})\s*(?:이|가)?\s*(?P<where>[가-힣]{{2,8}}(?:\s[가-힣]{{1,6}}){{0,2}}?)\s?(?:에\s?)?소재(?!지)(?![^.]{{0,20}}(?:이전|예정|제외|불가))")
SOMEWHERE = re.compile(r"(?:해당\s?)?지역\s?(?:내|안)?(?:의|에)?")  # 어느 지역인지 적지 않은 말. 제목에서 푼 지역이라 제목에만 있는 지역과 같이 본다
# '직접 생산하거나 국내 제조 기업과 주문자상표부착생산(OEM)', '제조·위탁하여 생산한': OWN_MAKE와 같은 말을 풀어 쓴 것. 다른 업종 이름이 있으면 쓰지 않는다
OWN_MAKE_LONG = re.compile(r"(?:직접|자체)\s?(?:생산|제조)[^.]{0,25}(?:OEM|주문자\s?상표)|(?:제조|생산)\s?[·ㆍ,/]\s?위탁[^.]{0,8}생산")
# '구미(본사)로 이전 계획 기업', '선정 후 60일 이내 구미 본사 이전 가능자': 다른 지역 기업을 위해 따로 둔 갈래(2026-12-30)
MOVE = re.compile(r"이전")
# '직접 개발ㆍ제조 또는 OEM 생산 기업': 업종이 아니라 자기 제품을 만들었는지를 묻는 말이라 신청자가 직접 확인한다(사용자 결정 2026-12-30, 127843)
OWN_MAKE = re.compile(r"[\s\-*○ㅇ·]*(?:(?:직접|자체)\s?(?:개발|제조|생산)(?:\s?[·ㆍ,/]\s?(?:개발|제조|생산))*|OEM\s?(?:생산|제조))(?:\s?(?:또는|및|,|/)\s?(?:OEM|ODM)\s?(?:생산|제조)?)?(?:\s?(?:하는|한))?\s?(?:기업|업체|제품|상품)?")
# '전시품목 : 공작기계, 금속가공기계', '출품 분야: ...': 무엇을 만드는 회사인지 묻는 말이라 업종 조건과 같다. 그 품목에 드는지 모르면 확인 필요다(사용자 결정 2026-12-30)
SHOWN = re.compile(r"[\s\-*○ㅇ·]*(?:주요\s?)?(?:전시|출품|전략)\s?(?:대상\s?)?(?:품목|분야|제품)\s*[:：]")
SHOWN_LINE = re.compile(r"(?m)^[^\w\n]*((?:주요\s?)?(?:전시|출품|전략)\s?(?:대상\s?)?품목\s*[:：]\s*[^\n]{2,200})$")  # 표가 놓친 전시품목 줄은 원문에서 줍는다
# '트레이드쇼 기업관 참가를 원하는 기업': 참가하고 싶다는 말뿐이고 업종 이름이 없으면 AI가 제목만 보고 붙인 업종 표시를 쓰지 않는다(2026-12-30)
JOINS = re.compile(r"[^,.]{0,40}(?:참가|참여)(?:를|을)?\s?(?:원하는|희망(?:하는)?)\s?(?:기업|업체)")
# '자동차, 뷰티, 식품, 기타': 끝에 기타까지 받는 산업 목록은 업종을 가르지 않는다(2026-12-30)
OPEN_LIST = re.compile(r"(?:[^,]+,){2,}[^,]*?(?:,|/|·|및)\s*기타\s*(?:산업|업종|분야)?\s*(?:등)?\s*\)?")
# '수산식품 생산업체 또는 수출업체'를 두 갈래로 나누면 뒤쪽에서 '수산식품'이 빠진다. 바로 앞에 이어 적은 문구의 업종을 함께 본다(2026-12-30)
BARE_TRADE = re.compile(r"(?:국내\s?)?(?P<n>(?:(?:수출|수입|수출입|유통|판매|제조|생산|가공)[·ㆍ,/\s]?)+(?:업체|기업|업자|회사))")
# '주관기관 자격을 갖춘 기업과 컨소시엄을 구성하여 참여 가능': 다른 자격 있는 회사가 있어야만 되는 갈래(사용자 결정 2026-12-30: 확인 필요)
PARTNER = re.compile(r"(?:자격|요건)(?:을|를)?\s?(?:갖춘|충족한|충족하는)\s?(?:기업|기관|업체)(?:과|와)\s?(?:의\s?)?(?:컨소시엄|공동)")
# '기술기반 창업기업 ※ 일반 자영업 등 기술기반이 아닌 업종 제외': 공고가 업종으로 가른다고 직접 밝혔다(사용자 결정 2026-12-30: 확인 필요)
TECH = re.compile(r"기술\s?기반")
NOT_TECH = re.compile(r"기술\s?기반이\s?아닌\s?(?:업종|기업|업체|창업)[^.]{0,10}제외")
# '3개월 이상 영업 중', '1년 이상 계속 운영 중인 기업': 예비창업자는 갖출 수 없다(2026-12-30)
RUNNING = re.compile(r"\d+\s?(?:년|개월)\s?이상\s?(?:계속\s?(?:하여\s?)?|정상\s?)?(?:영업|운영|사업을?\s?영위)\s?(?:을|를)?\s?(?:하고\s?있|중|한\s)")
# '지역 기준은 도입공장 소재지 기준(본사 위치와는 무관)', '본사가 울산이 아닌 경우, 울산 소재지 사업장에서': 본사가 다른 지역이어도 된다고 밝힌 공고(2026-12-30)
HQ_FREE = re.compile(rf"{_HQ}\s?(?:의\s?)?(?:위치|소재지|소재|주소)?(?:와|과)?(?:는|은)?\s?(?:무관|(?:상관|관계)\s?없)|{_HQ}(?:가|이)\s?[가-힣]{{2,8}}(?:이|가)\s?아닌\s?경우[^.]{{0,20}}?소재지?(?:한|의)?\s?{_SITE}(?![^.]{{0,25}}(?:제외|불가|불인정|수 없))")
# 업종처럼 보이지만 업종을 가르지 않는 말. 빼고 남은 말에 업종이 있을 때만 업종 조건으로 본다(2026-12-30).
# '국제무역 종사기업'은 수출기업처럼 무역을 하는지 묻는 말이다. '(식품, 가공품, 공산품 등)'은 공산품까지 받는다. '전통시장 소속'은 가게가 있는 자리, '디스플레이 특화단지 내 입주기업'의 디스플레이는 단지 이름이다
NOT_TRADE = re.compile(r"(?:국제\s?무역|수출입|무역)(?:에|을|를)?\s?(?:종사|수행)|\([^()]*공산품\s?등\)|(?:(?:전통시장|(?:골목형\s?)?상점가)(?:\s?(?:[·ㆍ,/]|및|또는)\s?)?)+\s?(?:소속|지정\s?구역)"
                       r"|(?:[가-힣A-Za-z·ㆍ]+\s?)?(?:특화|산업|농공|국가|일반|첨단)\s?단지\s?(?:내|에|안)?\s?입주(?:한|하고\s?있는|중인)?(?:\s?(?:기업|업체))?")
_CUT = re.compile(r"[.!?]\s|#{2,}|(?:제출|구비|신청|증빙)\s?서류|가점|우대|제외\s?대상")  # 여기를 넘으면 다른 이야기다
_PAPER = re.compile(r"(?:(?:제출|구비|신청|증빙)\s?서류|가점|우대|제외\s?대상)(?!.*(?:지원\s?대상|신청\s?자격))[^.!?#]*$")  # 서류·가점·제외 이야기 안에 적힌 지역
NEAR = 30  # 지역 문구 앞뒤로 이만큼까지만 본다(신청 서류·제외 대상에 적힌 본사·공장을 줍지 않게)
DUE = re.compile(r"(?:협약|계약|합격|선정)[^.]{0,8}일\s*(?:현재\s*)?기준")  # '최종 합격자 협약일 기준'

SYSTEM = f"""너는 정부 지원사업 공고를 읽고, 어떤 기업이 지금 신청할 수 있는지 가르는 표를 만든다. 입력은 공고 제목과 자격 구역 원문이다. 원문에 적힌 것만 쓰고 추측하지 않는다.

[신청자]
이 표는 지원을 신청하는 기업(또는 예비창업자)만 다룬다. 다른 사람에게 붙은 조건은 적지 않는다. 예: 지원받을 근로자·청년의 나이와 거주지, 따로 모집하는 전문가·강사·평가위원의 자격, 수행기관·은행의 조건.

[공통 common과 갈래 tracks]
common에는 모든 신청자가 갖춰야 하는 조건을 적는다. 신청할 수 있는 대상이 여럿이면 tracks에 갈래로 나눠 적는다. common을 모두 갖추고 갈래 하나의 조건을 모두 갖추면 신청할 수 있다. '또는', '중 하나', 대상을 늘어놓은 목록은 서로 다른 갈래다. 대상이 하나뿐이면 조건을 모두 common에 적고 tracks는 비운다.
- 지역처럼 제목이나 첫머리에서 모두에게 요구한 조건은 common이다. 아래 목록에서 다시 말하지 않아도 갈래에 흩어 놓지 않는다.
- 어떤 대상에만 붙는 조건은 그 갈래에만 적는다. 예: 'A시 기업. 단 B시 기업은 동의서를 내면 가능' → 갈래1 [지역 A], 갈래2 [지역 B, 동의서].
- 예외 대상('단, …은 업력 제한 없음')도 갈래로 적는다.
- 같은 종류의 값을 늘어놓은 것('중소·중견기업', '서울·경기 소재')은 갈래를 나누지 말고 한 조건의 values에 모두 적는다. 규모가 다른 기업을 '및'으로 이어도 하나면 된다는 뜻이다.
- 요약과 본문이 같은 내용을 되풀이하면 한 번만 적는다. 표현이 다르면 더 자세한 쪽을 쓴다.
- 업종마다 기준이 다르면 업종별로 갈래를 나눈다. 어느 갈래에나 드는 기준은 따로 알아볼 필요가 없도록 가장 엄격한 기준만 적은 갈래를 하나 더 둔다. 예: '제조업 10명 미만, 그 밖의 업종 5명 미만' → [제조업, 10명 미만], [5명 미만].

[조건 kind와 값]
- region: 사업장이 있어야 하는 지역. values에 정식 행정구역 이름('경기도 수원시', '부산광역시 사상구')을 적는다. '도내', '관내', '우리 시'는 제목의 지역으로 푼다. '비수도권'처럼 묶은 말은 해당 시·도를 모두 적고, '광주·전남'이나 '전남광주통합특별시'는 '광주광역시', '전라남도' 둘로 적는다. 전국이면 적지 않는다. 산업단지·지구처럼 행정구역보다 좁은 곳은 행정구역을 region으로, 그 구역 안이어야 한다는 것을 other로 적는다. 대표자·근로자의 집 주소는 region이 아니라 other다.
- company_type: {', '.join(TYPES)}. 이 목록에 있는 말만. '중소·벤처기업'은 중소기업이다.
- certification: {', '.join(CERTS)}. 이 목록에 있는 것만. '(예비)사회적기업'은 사회적기업과 예비사회적기업 둘 다 적는다. 목록에 없는 인증은 other다.
- business_age_years(창업한 지 몇 년, 달은 12로 나눈다), representative_age(대표자 나이), employees(기업의 상시 근로자 수), revenue_eok(연 매출, 억원): min과 max에 숫자를 적고, 그 숫자를 포함하면 include를 true로 한다. '이상·이하·이내'는 포함, '초과·미만'은 포함하지 않는다. 한쪽만 있으면 다른 쪽은 null이다.
- pre_founder_only: 사업자등록이 없는 예비창업자만 되는 갈래.
- other: 위로 적을 수 없는 조건. 업종, 특허·실적·등록 보유, 신용등급, 특정 사업 참여 등. 같은 뜻을 여러 문구가 되풀이하면 하나만 적는다.
quote에는 그 조건이 적힌 원문을 글자 그대로 짧게 옮긴다.

[언제 when]
- now: 신청할 때 이미 그래야 하는 사실.
- future_or_wish: 앞으로 할 일이나 바라는 것. 희망, 의향, 계획, 예정, 준비 중, 관심, '지원·컨설팅이 필요한', '(예비)수출기업'처럼 앞으로 할 기업도 되는 것. '수출 중이거나 수출하려는 기업'처럼 이미 했거나 앞으로 할 기업이 모두 되면 이것이다. 지역도 같다. '우리 시에 있거나 옮겨 올 예정인 기업'은 다른 지역 기업도 신청할 수 있으므로 지역 조건도 future_or_wish다.
  다만 필요한 까닭이 지금 있는 사실이면(직원이 휴직해서 대신할 사람이 필요함) now다.
- after_selection: 뽑힌 뒤 지킬 일. 이전 의무, 유지 의무, 결과 보고, 협약, 정산.
- formality: 신청하면 누구나 하는 절차나 당연한 상태. 서류 제출, 사업자등록이 되어 있음, 정상 영업 중, 법에 따른 기업이라는 말, 사업 취지에 맞을 것. 여행업·공장·농업경영체 등록처럼 일부만 가진 등록은 형식이 아니라 now다.

[제외 exclusions]
'이런 기업은 제외'는 exclusions에 원문을 적는다(체납, 휴폐업, 중복 지원, 제외 업종 등). 갈래에는 적지 않는다. 다만 지역·규모·매출·인원·업력으로 제외하면 뒤집어서 common의 조건으로 적는다. 예: '매출 100억원 이상 제외' → revenue_eok max 100, 포함 안 함.
우대·가점·우선 지원은 어디에도 적지 않는다.

complete: 신청 대상을 다 읽었으면 true. 원문이 잘렸거나, 대상 목록이 '등'으로 끝나 다른 대상이 더 있거나, 대상이 적혀 있지 않으면 false."""


def schema() -> dict:
    num = {"type": ["number", "null"]}

    def obj(p: dict) -> dict:
        return {"type": "object", "additionalProperties": False, "properties": p, "required": list(p)}
    cond = obj({"quote": {"type": "string"}, "when": {"enum": WHEN}, "kind": {"enum": KINDS}, "values": {"type": "array", "items": {"type": "string"}},
                "min": num, "min_include": {"type": "boolean"}, "max": num, "max_include": {"type": "boolean"}})
    return obj({"common": {"type": "array", "items": cond}, "tracks": {"type": "array", "items": obj({"name": {"type": "string"}, "conditions": {"type": "array", "items": cond}})},
                "exclusions": {"type": "array", "items": {"type": "string"}}, "complete": {"type": "boolean"}})


class Reader(rd.Client):
    def body(self, text: str) -> dict:
        return {"model": self.name, "reasoning_effort": self.effort, "max_completion_tokens": 32000,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "notice_table", "strict": True, "schema": schema()}}}


def read(rows: list[dict], out: Path, key: str, mask, workers: int = 6, seconds: float | None = None) -> dict:
    """공고마다 표 하나를 받아 out에 덧붙인다. 이미 받은 공고는 부르지 않는다. mask는 연락처를 가리는 함수. seconds가 지나면 남은 공고는 시작하지 않는다."""
    t0 = time.time()
    client, lock, stats = Reader("luna", {"OPENAI_API_KEY": key}), threading.Lock(), Counter()
    done = {(r["notice_id"], r.get("source_hash")) for r in rd.read_jsonl(out) if r.get("table")}

    def one(r: dict) -> None:
        if seconds is not None and time.time() - t0 > seconds:
            with lock:
                stats["not_started"] += 1
            return
        rec = {"notice_id": r["notice_id"], "source_hash": r.get("source_hash")}
        try:
            raw, u = client.complete(f"제목: {(r.get('notice_meta') or {}).get('title') or r.get('title') or ''}\n\n{mask(r['source_text'])}")
            rec.update(table=json.loads(raw), usage=u)
        except Exception as ex:  # noqa: BLE001 — 한 공고 실패가 전체를 멈추지 않게 기록만 남긴다
            rec["error"] = f"{type(ex).__name__}: {str(ex)[:120]}"
        with lock:
            stats["error" if rec.get("error") else "ok"] += 1
            for k in ("prompt_tokens", "completion_tokens"):
                stats[k] += (rec.get("usage") or {}).get(k, 0)
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, [r for r in rows if (r["notice_id"], r.get("source_hash")) not in done]))
    return {**stats, "seconds": round(time.time() - t0)}


# ---------- 표를 엔진이 읽는 조건으로 ----------
def _number(c: dict) -> list[tuple[str, float]]:
    return [(("GTE" if c["min_include"] else "GT"), c["min"])] * (c["min"] is not None) + [(("LTE" if c["max_include"] else "LT"), c["max"])] * (c["max"] is not None)


def _renamed(c: dict, text: str) -> dict:
    """없어진 행정구역 이름(인천 중구·동구·서구, 2026-07 개편)을 지금 이름으로. 옛 이름이 원문에 있을 때만 바꾸고, 바꾼 표시(renamed)를 남긴다."""
    if c["kind"] != "region" or all(map(_region, c["values"])):
        return c
    g, out = label_eval.rg(), []
    old = {v["full_name"]: g.successors.get(k) for k, v in g.retired.items()}
    for v in c["values"]:
        name = " ".join(v.split())
        now = None if _region(v) else [g.nodes[x]["full_name"] for x in old.get(name) or [] if x in g.nodes]
        if now and name.split()[-1] in text:
            out += now
        else:
            out.append(v)
    return {**c, "values": list(dict.fromkeys(out)), "renamed": True} if out != c["values"] else c


def _written(c: dict, text: str, title: str) -> bool:
    """적은 값이 근거 문구에 있나. 지역은 제목에서 풀었을 수도 있다."""
    if c["kind"] in UNIT:
        said = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", c["quote"])}
        near = .09 if c["kind"] == "business_age_years" else .02  # '3년 초과'를 37개월로 적기도 한다
        ok = all(any(abs(v - s * k) < near for s in said for k in (1, 1 / 12, 1e4, 1e3, .1, .01)) for _, v in _number(c))
        return ok or c["kind"] == "business_age_years" and re.search("[일이삼사오육칠]\\s*년", c["quote"]) is not None
    if c.get("renamed"):
        return all(map(_region, c["values"]))
    if c["kind"] == "region":
        return "수도권" in c["quote"] or all(_region(v) and (v.split()[-1][:2] in text + title or SHORT.get(v, "없음") in text + title) for v in c["values"])
    return True


def _heads(c: dict) -> tuple[dict, bool] | None:
    """직접 확인할 조건으로 읽힌 직원 수 문구면 (직원 수 조건, 그 문구에 다른 조건이 없는가)."""
    m = HEADS.fullmatch(c["quote"].strip()) if c["kind"] == "other" else None
    if not m:
        return None
    n, low = float(m["n"].replace(",", "")), m["op"] in ("이상", "초과")
    return {**c, "kind": "employees", "values": [], "min": n if low else None, "max": None if low else n,
            "min_include": m["op"] == "이상", "max_include": m["op"] in ("이하", "이내")}, not m["trade"]


def _anchor(text: str, quote: str) -> tuple[int, int] | None:
    """근거 문구의 원문 자리. 뒷부분을 조금 다르게 옮겼으면 원문과 같은 앞부분(6자 이상)을 쓴다."""
    q = quote.strip()
    if "\\" in text and "\\" not in q and rd.anchor(text, q) is None:  # 원문의 '도내\\*'를 '도내*'로 옮긴다. 역슬래시는 화면에 보이지 않는 표시다
        m = re.search(r"[\s\\]*".join(re.escape(x) for x in q if not x.isspace()), text) if q else None
        if m:
            return m.span()
    return next((at for n in range(len(q), 5, -1) if (at := rd.anchor(text, q[:n]))), None) if len(q) > 5 else rd.anchor(text, q)


def _now(c: dict) -> dict | None:
    """지금 따질 조건이면 그 조건, 아니면 None. 모델이 언제(when)를 잘못 고른 것이 뚜렷한 두 가지는 바로잡는다. 종류(kind)를 잘못 고른 집 주소와 농지도 직접 확인할 조건(other)으로 돌린다.
    - '「소상공인기본법」에 따른 소상공인'은 누구나 갖춘 형식(formality)이 아니라 규모 조건이다.
    - '협약일 기준'으로 보는 대표자 나이·주소는 뽑힌 뒤의 일이 아니라 그날 갖춰야 하는 자격이다. 주소는 사업장 지역이 아니므로 직접 확인할 조건(other)으로 둔다."""
    if c["when"] == "now" and c["kind"] == "region" and (LIVES.search(c["quote"]) or LAND.search(c["quote"])) and not _WORKPLACE.search(c["quote"]):
        return {**c, "kind": "other"}  # 사람이 사는 곳이나 농지의 자리를 사업장 지역으로 읽어 다른 지역 기업을 미충족으로 내지 않는다(2026-12-28)
    if c["kind"] == "pre_founder_only" and c["when"] == "future_or_wish":
        return c  # '예비 창업자: 2027. 6. 30.까지 사업자등록증 취득이 가능한 자': 앞으로의 일이 섞여도 지금 예비창업자여야 한다(2026-12-30)
    if c["when"] == "now" or c["kind"] == "company_type" and c["when"] == "formality" and c["values"]:
        return c
    if DUE.search(c["quote"]):
        if c["kind"] == "representative_age":
            return c
        if c["kind"] in ("region", "other") and LIVES.search(c["quote"]) and (c["kind"] == "region" or not MOVE.search(c["quote"])):
            return {**c, "kind": "other"}  # 모델이 집 주소를 처음부터 other로 적기도 한다(2026-12-30). 옮겨 오면 되는 것은 그대로 둔다
    return None


# 소상공인 뜻풀이에 나오는 업종 묶음
SIZE_TRADE = re.compile(r"광업[^.]{0,20}(?:제조|건설|운수)|(?:제조|건설)업?[^.]{0,20}(?:광업|운수|운송)|^\W*(?:그\s?(?:외|밖)|기타\s?업종|위\s?업종\s?외|제\s?1호\s?외)|도\s?[·ㆍ,]?\s?소매[^.]{0,20}(?:숙박|서비스)")
# '2026. 7. 1. 이후 사업자등록증을 취득한 자', '개업연월일이 2026년 8월 31일 이전': 날짜로 적은 업력 조건
SINCE = re.compile(r"(?P<y>20\d\d)\s?[.년]\s?(?P<m>\d\d?)\s?[.월]\s?(?P<d>\d\d?)\s?[.일]?\s?(?P<way>이후|부터|이전|까지)")
OPENED = re.compile(r"사업자\s?등록|개업|사업\s?개시")
NOT_OPENED = re.compile(r"폐업|재창업|재개업|예비|예정|가능|이전(?:하|한|할)|제외|아니|않|대출|납부|매출")
# '현장애로기술지원 완료기업', '지원유형 선정기업': 앞선 지원을 이미 받은 회사만 되는 갈래. 받았는지 모르므로 확인 필요다(2026-12-30)
STAGED = re.compile(r"(?:지원|과제|유형)\s?(?:평가\s?)?(?:성공\s?)?(?:완료|선정)\s?(?:기업|업체)|성공\s?완료\s?기업|계획\s?중\s?/\s?완료\s?기업")
# '경북PRIDE기업 102개사', '’23년도 이후 키친인큐베이터 선정 기업(팀)', '구축사업에 선정되어 협약 완료한 기업': 이미 지정·선정된 회사만 된다. 뽑혔는지 묻지 않으므로 확인 필요다(사용자 결정 2026-12-30).
# '수혜기업', '참여기업'처럼 지원을 받은 적이 있는지만 묻는 말과 '미선정 기업'은 넣지 않는다
PICKED = re.compile(r"PRIDE\s?기업|프라이드\s?기업|(?<![미재])선정(?:된|한)?\s?(?:기업|업체|팀)(?!\s?(?:은|는|의|에|이|을)\s)|선정되어\s?[^.]{0,10}(?:협약|완료)[^.]{0,8}(?:기업|업체)|지정(?:된)?\s?업소"
                    # '통상변화대응지원 기업으로 지정된 기업', '1단계에 선정된 소상공인', '혁신금융서비스 지정기업'(2026-12-31). 대기업 계열로 지정된 곳을 말하는 제외 문구는 넣지 않는다
                    r"|(?<!관계회사로 )(?<!계열회사로 )(?<!집단으로 )(?<![미재])(?:선정|지정)(?:된|받은)\s?(?:기업|업체|팀|소상공인|중소기업)(?!\s?(?:은|는|의|에|이|을)\s)|(?<![가-힣]미)(?<!미)지정\s?기업(?!\s?(?:은|는|의|에|이|을)\s)")
# 규모가 희망 문구 안에만 적힌 때: '중소기업 재직자를 대상으로 훈련을 희망하는 기업', '수출을 희망하는 중소기업'
WISHED_SIZE = re.compile(r"^(?P<a>중소기업|소상공인)\s?(?:의\s)?재직자|(?:희망|준비|예정|필요)(?:하는|한|인|\s?중인)\s?(?:국내\s)?(?P<b>중소기업|소상공인)$")
# '자동차산업 발전에 공헌한 자': 업종이 아니라 공적을 묻는 말이다. 신청자가 직접 확인한다
# '복합소재 융합 특수목적기계 분야의 기술·제품을 보유한 기업', '자동차 대체부품 분야에 활용하고자 하는 기업': 어느 분야의 회사인지 묻는 말이다(2026-12-30)
FIELD_OF = re.compile(r"(?P<name>[가-힣A-Za-z0-9&·ㆍ]+)\s?(?:\([^()]*\)\s?)?분야(?:의\s[^.]{0,30}?(?:기술|제품|역량)[^.]{0,20}?(?:을|를)\s?(?:보유|갖춘|갖추고)|에\s?활용하(?:고자|려는|는))")
# '비영리법인·협회·단체', '관내 수협', '창업기획자, 벤처투자회사': 회사라면 누구나가 아니라 그런 기관만 드는 갈래(2026-12-30). '법인'만 적은 말은 회사도 들므로 넣지 않는다
BODY = (r"비영리\s?(?:민간\s?)?(?:법인|단체)|협회|단체|대학교?|산학협력단|공공기관|연구기관|의료기관|기술지주회사|신기술창업전문회사|창업기획자|액셀러레이터|벤처투자회사|신기술사업금융업자"
        r"|수협|농협|축협|(?:수산업|농업|축산업)협동조합|농협조직|조합공동사업법인|산림조합")
BODIES_ONLY = re.compile(rf"(?:(?:관내|도내|국내)\s)?(?:(?:{BODY})(?:\s?(?:[,·ㆍ/()]|및|또는|등|기관(?!이|을))\s?)*)+")
# '기타 원장이 필요하다고 인정하는 기업': 드는지 회사가 스스로 알 수 없다(2026-12-30)
BY_HEAD = re.compile(r"(?:장|장관|군수|구청장|도지사)(?:이|가)\s?[^.]{0,20}?인정(?:한|하는)\s?(?:기업|기관|업체|단체|자)")
MERIT = re.compile(r"(?:공헌|기여)(?:한|하신)|공(?:이|로가)\s?(?:큰|있는)")


AWARD = re.compile(r"(?<!공)유공|포상|표창")


def opened(quote: str, today: date) -> tuple[bool, float] | None:
    """날짜로 적은 업력 조건의 (그날 이후인가, 그날부터 지금까지 몇 년)."""
    m = SINCE.search(quote)
    if not m or not OPENED.search(quote) or NOT_OPENED.search(quote):
        return None
    try:
        day = date(int(m["y"]), int(m["m"]), int(m["d"]))
    except ValueError:
        return None
    return m["way"] in ("이후", "부터"), (today - day).days / 365.25


def _registered(quote: str) -> str | None:
    """사업자등록을 마친 기업이어야 한다는 문구면 "#"(예비창업자는 탈락), 짐작하게 하는 문구면 "+"(예비창업자는 확인 필요)."""
    if REGISTERED.search(quote) and not NOT_REGISTERED.search(quote) or ACTIVE.search(quote) and not NOT_ACTIVE.search(quote):
        return "#"
    return "+" if HOLDS.search(quote) and not NOT_HOLDS.search(quote) else None


def _not_applicant(own: list[str], conditions: list[dict]) -> str | None:
    """이 갈래로 기업이 통과하면 안 되는 까닭이 되는 문구. own은 갈래가 따로 요구하는 조건 번호들.
    - 누구를 통해 신청하라는 말만 적힌 갈래('해외영상물은 한국 서비스업체를 통해 신청'): 신청 대상이 아니라 신청 방법이다.
    - 기업이 아닌 신청자의 갈래('마을')."""
    if not own:
        return next((c["quote"] for c in conditions if c["when"] == "formality" and ROUTE.search(c["quote"])), None)
    return next((i[1:] for i in own if i[0] == "?" and (NOT_FIRM.fullmatch(i[1:].strip()) or NONPROFIT.fullmatch(i[1:].strip()) or NOT_BUSINESS.search(i))), None)


def _sized(table: dict) -> dict:
    """희망 문구에만 적힌 기업 규모를 지금 조건으로도 넣는다. 희망은 앞으로의 일이지만 중소기업인 것은 지금의 사실이다(2026-12-30)."""
    def more(conds: list[dict], have: bool) -> list[dict]:
        if have or any(c["kind"] == "company_type" for c in conds):
            return conds
        hit = next(((c, m["a"] or m["b"]) for c in conds if c["kind"] == "other" and c["when"] == "future_or_wish" and (m := WISHED_SIZE.search(c["quote"].strip()))), None)
        return [*conds, {**hit[0], "kind": "company_type", "when": "now", "values": [hit[1]]}] if hit else conds
    if any(c["kind"] == "company_type" for t in table["tracks"] for c in t["conditions"]):
        common = table["common"]  # 갈래마다 규모가 다르면 공통으로 넣지 않는다
    else:
        common = more(table["common"], False)
    have = any(c["kind"] == "company_type" for c in common)
    return {**table, "common": common, "tracks": [{**t, "conditions": more(t["conditions"], have)} for t in table["tracks"]]}


FIVE_ONLY = {"음식점·외식", "도소매·전통시장", "관광·숙박", "정보통신·소프트웨어", "콘텐츠·게임·영상"}  # 소상공인 10인 기준(광업·제조업·건설업·운수업)에 들지 않는 업종 이름


def _small_business(table: dict) -> dict:
    """소상공인 공고가 '제조·건설·운수·광업 10인 미만, 그 외 5인 미만'을 갈래로 적은 것은 소상공인의 뜻풀이다. 갈래마다 업종을 다시 묻지 않고 10인 미만인지만 본다(2026-12-30)."""
    if not any(c["kind"] == "company_type" and c["values"] == ["소상공인"] for c in table["common"]) or not table["tracks"]:
        return table

    def tops(c: dict) -> list[float]:
        return [v for op, v in _number(c) if op in ("LTE", "LT")] if FIELD.get(c["kind"]) == "EMPLOYEE_COUNT" else []
    sizes = [c for t in table["tracks"] for c in t["conditions"] if tops(c)]
    if {v for c in sizes for v in tops(c)} != {5, 10}:
        return table
    ten = next(c for c in sizes if 10 in tops(c))
    tracks = [{**t, "conditions": [*(c for c in t["conditions"] if not tops(c) and not (c["kind"] in ("other", "industry") and SIZE_TRADE.search(c["quote"]))), ten]} for t in table["tracks"]]
    return {**table, "tracks": tracks}


def rows_of(row: dict, table: dict) -> tuple[list[dict], list[tuple[list[str], int]]]:
    """(엔진 조건들, 갈래마다 (조건 번호, 그 가운데 앞쪽 공통 조건 수)). 엔진이 비교할 수 없는 조건은 앞에 '?'(직접 확인), '!'(근거 없음), '#'·'+'(사업자등록), '@'(제목에만 있는 지역), '~'(앞으로의 일·희망), '#'(예비창업자만 걸리는 사업자등록 조건)를 붙인다."""
    table = _sized(_small_business(table))
    nid, text, title = row["notice_id"], row["source_text"], (row.get("notice_meta") or {}).get("title") or ""
    founders = FOUNDER_OK.search(text + " " + title) is not None
    conds, tracks = {}, []
    # 표가 형식 절차(formality)로 읽은 줄은 판정에서 빠지므로 놓친 것과 같이 원문에서 다시 줍는다(2026-12-31)
    quotes = [c["quote"] for t in [{"conditions": table["common"]}, *table["tracks"]] for c in t["conditions"] if c["when"] != "formality"]
    areas = [a for a in dict.fromkeys(m[1].strip() for m in AREA.finditer(text)) if not OPEN_AREA.search(a) and industries.required(a) and len(industries.named(a)) > 1 and not any(a in q or q.strip() in a for q in quotes)]
    if not any(SHOWN.match(q) for q in quotes):
        areas += list(dict.fromkeys(m[1].strip() for m in SHOWN_LINE.finditer(text)))[:1]
    for t in table["tracks"] or [{"conditions": []}]:
        ids, shared = [], 0
        for n, c in enumerate(table["common"] + t["conditions"]):
            if n == len(table["common"]):
                shared = len(dict.fromkeys(ids))
            wish = "~" + c["quote"] if c["when"] == "future_or_wish" else None
            mark = _registered(c["quote"]) if not founders and c["when"] in ("now", "formality") else None
            if mark and _anchor(text, c["quote"]):
                ids.append(mark + c["quote"])
            raw, c = c, _now(c)
            if c is None:
                moves = "~" + raw["quote"] if n >= len(table["common"]) and raw["kind"] == "region" and MOVE.search(raw["quote"]) else None
                ids += [wish or moves] if wish or moves else []
                continue
            c = _renamed(c, text + " " + title)
            at = _anchor(text, c["quote"])
            if at and (heads := _heads(c)):
                if not heads[1]:  # '제조업 : 상시근로자 10인 미만'의 업종은 따로 확인한다
                    ids.append("?" + c["quote"])
                c = heads[0]
            ops = _number(c) if c["kind"] in UNIT else [("IN", c["values"])] if c["values"] else [("IN", ["예비창업자"])] if c["kind"] == "pre_founder_only" else []
            if c["kind"] == "other" or not ops:
                ids.append("?" + c["quote"])
            elif c["kind"] == "region" and (at is None and c["quote"].strip() in title or SOMEWHERE.fullmatch(c["quote"].strip())) and all(map(_region, c["values"])):
                codes = [_region(v) for v in c["values"]]
                if {_region("광주광역시"), _region("전라남도")} <= set(codes):
                    codes.append(_region("전남광주통합특별시"))
                ids.append("@" + "|".join(dict.fromkeys(codes)))
            elif at is None or not _written(c, text, title):
                ids.append("!" + c["quote"])
            else:
                if c["kind"] == "region" and {_region("광주광역시"), _region("전라남도")} <= set(map(_region, c["values"])):
                    ops = [("IN", [*c["values"], "전남광주통합특별시"])]  # 두 곳을 다 받으면 '전남광주통합특별시'만 고른 회사도 그 안에 있다(2026-12-30)
                for op, v in ops:
                    v = ["예비창업자"] if c["kind"] == "pre_founder_only" else v
                    i = make_id(nid, "ELIGIBILITY", at[0], at[1], f"{c['kind']}|{op}|{v}")
                    f = FIELD[c["kind"]]
                    conds[i] = {"gold_condition_id": i, "condition_type": "ELIGIBILITY", "field": f, "category": f, "operator": op, "value": v,
                                "unit": UNIT.get(c["kind"]), "raw_text": text[at[0]:at[1]], "evidence_reference": {"start_char": at[0], "end_char": at[1]},
                                "review_status": "VERIFIED", "verification_method": "AUTO", "reference_date_type": "UNKNOWN", "source_field": row.get("source_field")}
                    ids.append(i)
        ids += ["?" + a for a in areas]
        tracks.append((list(dict.fromkeys(ids)), shared))
    if len(tracks) > 1 and any(ids[n:] for ids, n in tracks):  # 막지 않고 확인 필요로만 둔다. 다른 갈래로는 그대로 통과한다
        for (ids, n), t in zip(tracks, table["tracks"]):
            if quote := _not_applicant(ids[n:], t["conditions"]):
                ids.append("!" + quote)
    return list(conds.values()), tracks


# 업종마다 숫자가 다르면 분명한 상한이 아니다: '제조업: 10인 미만'. '50인 미만 사업장 … 소기업 규모 사업장 포함'처럼 상한을 넘어도 되는 예외가 이어져도 그렇다
TRADE_CAP = re.compile(r"(?:제조|건설|운수|광업|서비스|도소매|업종)[^.]{0,20}?\d[\d,]*\s?(?:인|명|억)|\d[\d,]*\s?(?:인|명|억)[^.]{0,12}?(?:제조|건설|운수|광업|서비스|도소매)업")  # 인용한 문구 바로 뒤에 이어진 업종별 숫자(2026-12-31)
BY_TRADE = re.compile(r"업종|제조업|광업|건설업|운수업|서비스업|도소매|도매|소매|그\s?(?:외|밖)|기타")


EXCEPT = re.compile(r"(?:사업장|기업|업체|사업자)도?\s?(?:포함|가능)|(?:사업장|기업|업체|사업자|이상|초과)도\s?(?:[가-힣]{1,4}\s?)?(?:포함|가능)")


def _firm(conds: list[dict], founders: bool, text: str) -> dict[str, str]:
    """입력한 값과 어긋나면 '확인 필요'가 아니라 '신청 불가'로 확정하는 조건 {조건 번호: 종류}(사용자 결정 2026-12-30).
    - only: 예비창업자만 받는 조건. 이미 사업 중인 회사는 안 된다.
    - cap: 직원 수·매출의 분명한 상한. 상한이 여러 개이거나 업종마다 다르면 넣지 않는다.
    - since: '개업 후 3개월 이상'처럼 사업을 해 온 기간. 예비창업자는 안 된다. 공고가 예비창업자를 말하면 넣지 않는다."""
    out: dict[str, str] = {}
    for f in ("EMPLOYEE_COUNT", "REVENUE"):
        caps = [c for c in conds if c["field"] == f and c["operator"] in ("LTE", "LT")]
        if len({(c["operator"], c["value"]) for c in caps}) == 1 and not any(
                BY_TRADE.search(c["raw_text"]) or EXCEPT.search(near := text[(e := c["evidence_reference"])["start_char"]:e["end_char"] + 80]) or TRADE_CAP.search(near[e["end_char"] - e["start_char"]:]) for c in caps):
            out.update({c["gold_condition_id"]: "cap" for c in caps})
    for c in conds:
        if c["field"] == "APPLICANT_TYPE" and c["value"] == ["예비창업자"]:
            out[c["gold_condition_id"]] = "only"
        elif c["field"] == "BUSINESS_AGE" and c["operator"] in ("GTE", "GT") and c["value"] and not founders and "미만" not in c["raw_text"]:
            out[c["gold_condition_id"]] = "since"
    return out


def _full(row: dict, conds: list[dict]) -> dict:
    """조건들을 정답 파일의 한 행 모양으로."""
    return {**row, "gold_conditions": conds, "missed_condition_candidates": [], "whole_notice_conditions_complete": True, "review_status": "VERIFIED",
            "gold_logic_roots": [{"node_type": "CONDITION_REF", "condition_id": c["gold_condition_id"]} for c in conds],
            "adjudication_status": "REVIEWED_COMPLETE", "reviewer": "auto-table", "verification_method": "AUTO", "reviewed_at": "2026-12-24T00:00:00+09:00"}


def _notice(row: dict, conds: list[dict], gold: dict | None = None) -> dict | None:
    """gold: 미리 한꺼번에 바꿔 둔 엔진 입력(`judges`). 없으면 이 공고만 바꾼다."""
    if not conds:
        return None
    nid = row["notice_id"]
    n = {"notice_id": nid, "source": "BIZINFO", "conditions": [], "text_requirements": "unparsed"}
    gold_bridge.attach([n], {nid: gold if gold is not None else mc.engine_input([_full(row, conds)], True)[nid]})
    return n


def title_note(regions: list[str], p: ev.Profile) -> str:
    """본문에는 지역 제한이 없고 제목에만 지역이 있을 때의 사유. 입력이 비었거나 넓은 것과 정말 다른 지역인 것을 나눠, 무엇을 하면 되는지 알린다(2026-12-28)."""
    rg = label_eval.rg()
    names = ", ".join(rg.name(r) for r in regions)
    if not p.region:
        return f"소재지 미입력. 지역을 입력하면 확인할 수 있음 ({TITLE_REGION}: {names})"
    if {p.region, *rg.ancestors(p.region)} & set(regions):  # 상태는 충족이다
        return f"사업장이 {TITLE_REGION}({names})에 있음"
    if any(p.region in rg.ancestors(r) for r in regions):
        return f"{ev.H3_REASON} ({TITLE_REGION}: {names})"
    return TITLE_NOTE


def track_state(states: list[str]) -> str:
    return next((s for s in (ev.UNSAT, ev.UNK, GUIDE) if s in states), ev.SAT)


def _share_region(row: dict, tables: list[dict | None]) -> list[dict | None]:
    """한 번은 지역을 제목에서 옮겼지만 나머지 두 번은 모두에게 요구하는 같은 지역을 본문에서 찾았으면, 그 본문 문구를 근거로 쓴다.
    두 문구가 다 '광양시'처럼 지역 이름뿐이면 문의처일 수도 있어 쓰지 않는다."""
    text, title = row["source_text"], (row.get("notice_meta") or {}).get("title") or ""

    def codes(c: dict) -> frozenset:
        return frozenset(map(_region, c["values"]))

    def found(t: dict | None) -> dict:
        return {codes(c): c["quote"] for c in (t or {}).get("common", []) if c["kind"] == "region" and c["when"] == "now" and c["values"]
                and _anchor(text, c["quote"]) and _written(c, text, title)}
    seen, out = [found(t) for t in tables], []
    for k, t in enumerate(tables):
        rest = [s for j, s in enumerate(seen) if j != k]

        def fix(c: dict) -> dict:
            if len(rest) < 2 or c["kind"] != "region" or c["when"] != "now" or not c["values"] or c["quote"].strip() not in title or _anchor(text, c["quote"]):
                return c
            key = codes(c)
            said = [s[key] for s in rest if key in s] if None not in key else []
            full = [q for q in said if _region(q.strip()) is None and not any(q.strip() in v for v in c["values"])]
            return {**c, "quote": full[0]} if len(said) == len(rest) and full else c
        out.append(t and {**t, "common": [fix(c) for c in t["common"]], "tracks": [{**x, "conditions": [fix(c) for c in x["conditions"]]} for x in t["tracks"]]})
    return out


def _parse(row: dict, t: dict | None) -> tuple[list[dict], list]:
    return rows_of(row, t) if t and (t["common"] or t["tracks"]) else ([], [])


class Judge:
    """공고 하나를 표 세 벌로 준비해 두고 신청자마다 판정한다."""

    def __init__(self, row: dict, tables: list[dict | None], today: date | None = None, ready: list[tuple] | None = None):
        self.today, self.reads = today or date.today(), []
        self.firm: dict[str, str] = {}
        self.small: set[str] = set()  # 소상공인 뜻풀이에서 합친 10인 미만 조건
        self.founders = founders = FOUNDER_OK.search(row["source_text"] + " " + ((row.get("notice_meta") or {}).get("title") or "")) is not None
        made: dict[tuple, dict | None] = {}  # 조건이 똑같은 표는 엔진 입력을 함께 써서 판정도 한 번만 한다(조건 번호에 자리·종류·값이 들어 있다)
        for t, (conds, tracks, gold) in zip(tables, ready or [(*_parse(row, t), None) for t in _share_region(row, tables)]):
            firm = _firm(conds, founders, row["source_text"])
            if t and _small_business(t) is not t:  # 소상공인 뜻풀이의 10인은 업종마다 다른 수라 분명한 상한이 아니다
                self.small |= {c["gold_condition_id"] for c in conds if c["field"] == "EMPLOYEE_COUNT"}
                firm = {i: k for i, k in firm.items() if k != "cap" or next(c["field"] for c in conds if c["gold_condition_id"] == i) != "EMPLOYEE_COUNT"}
            self.firm.update(firm)
            key = tuple(c["gold_condition_id"] for c in conds)
            if key not in made:
                made[key] = _notice(row, conds, gold)
            self.reads.append((made[key], tracks, any(c["field"] == "BUSINESS_LOCATION" for c in conds), bool(t and t["complete"])))
        self.placed = any(c["kind"] == "region" for t in tables if t for x in [t["common"], *(k["conditions"] for k in t["tracks"])] for c in x)  # 지역을 읽은 표가 하나라도 있나
        name = next((x for x in reversed(title_regions(row)) if x), None)
        self.trades: dict[str, list[str]] = row.get("industry_labels") or {}  # AI가 업종 조건이라고 표시한 문구: 분명히 드는 업종(tools/industry_label.py)
        # AI에 업종 표시를 물은 공고에서는 고른 업종 이름을 AI가 점검해 남긴 이름하고만 맞댄다. 낱말만 같으면('해양수산 분야'와 농림수산·식품) 들지 않는 회사가 많다(2027-01-01)
        self.asked = "industry_labels" in row
        self.text, self.sites = " ".join(row["source_text"].split()), {}
        self.branch = BRANCH.search(self.text) is not None
        self.branch = self.branch or any(not _PAPER.search(self.text[max(0, m.start() - NEAR):m.start()]) for m in ANY_ADDRESS.finditer(self.text))
        self.branch = self.branch or any(not _PAPER.search(self.text[max(0, m.start() - NEAR):m.start()]) for m in HQ_FREE.finditer(self.text))
        places = {w[:2] for t in tables if t for x in [t["common"], *(k["conditions"] for k in t["tracks"])] for c in x if c["kind"] == "region" for v in c["values"] for w in (v.split()[-1:] + [SHORT.get(v, "")]) if w}
        self.branch = self.branch or SITE_MEANS.search(self.text) is not None
        self.branch = self.branch or any(m["where"].split()[0][:2] in places and re.search(r"공장|지사|지점|분점|영업소|연구소", m.group()) and not re.search(r"모두|각각|전부|동시", m.group()) and not _PAPER.search(self.text[max(0, m.start() - NEAR):m.start()]) for m in SITES_IN.finditer(self.text))
        if not re.search(_HQ, self.text) and not any(c["kind"] == "region" and "사업장" in c["quote"] for t in tables if t for c in t["common"]):  # '다음 중 1가지: 경북도내 소재한 공장등록증 보유 / …': 공장만 그 지역에 있어도 되는 갈래가 있다
            self.branch = self.branch or any(LOCAL_PLANT.search(c["quote"]) for t in tables if t and len(t["tracks"]) > 1 for k in t["tracks"] for c in k["conditions"] if c["when"] == "now")
        self.award = AWARD.search((row.get("notice_meta") or {}).get("title") or "") is not None  # 포상 공고의 '자동차 분야에서 공헌한 자'는 업종이 아니라 공적을 묻는다
        self.tech_only = NOT_TECH.search(self.text) is not None
        quotes = {" ".join(c["quote"].split()) for t in tables if t for x in [t["common"], *(k["conditions"] for k in t["tracks"])] for c in x if c["kind"] == "other" and c["when"] == "now"}
        self.after: dict[str, str] = {}  # 앞말이 잘린 문구: 원문에서 바로 앞에 이어진 업종 문구
        for q in quotes:
            if m := BARE_TRADE.fullmatch(q):
                near = next((o for o in sorted(quotes, key=len, reverse=True) if o != q and not o.endswith(m["n"]) and re.search(re.escape(o) + r"\s?(?:또는|혹은|및|,)\s?" + re.escape(m["n"]), self.text)), None)
                if near:
                    self.after[q] = near
        self.plant_ok = LOCAL_PLANT.search(self.text) is not None and not re.search(_HQ, self.text)
        self.title = _region(name) if name and not NO_LIMIT.search(row["source_text"]) else None

    @staticmethod
    def field_of(quote: str) -> bool:
        """어느 분야의 기술·제품을 가진 회사인지 묻는 문구인가. '모든 분야의 기술을 보유한'은 업종을 가르지 않는다."""
        m = FIELD_OF.search(quote)
        return m is not None and industries.names_trade(m["name"]) and not industries.open_to_all(quote)

    def site_counts(self, quote: str) -> bool:
        """이 지역 조건이 본사가 아닌 공장·지점으로도 채워지는가."""
        q = " ".join((quote or "").split())
        if q not in self.sites:
            spots = [m.start() for m in re.finditer(re.escape(q), self.text)] if q else []
            spots = [s for s in spots if not _PAPER.search(self.text[max(0, s - NEAR):s])]
            around = [q, *(_CUT.split(self.text[max(0, s - NEAR):s])[-1] + q + _CUT.split(self.text[s + len(q):s + len(q) + NEAR])[0] for s in spots)]
            plant = PLANT.search(q) or any(BUILD_SITE.search(x) for x in around)
            self.sites[q] = bool(self.branch or NO_PLANT.search(q) or any(EITHER.search(x) or PLANT_TOO.search(x) for x in around) or plant and not any(re.search(_HQ, x) for x in around)
                                 or self.plant_ok and any(WORKSITE.search(x) for x in around))
        return self.sites[q]

    def look(self, k: int, p: ev.Profile, done: dict | None = None) -> tuple[str, list[str], list[dict]]:
        """표 하나의 (결론, 까닭, 결론을 낸 갈래의 조건별 상태). 조건별 상태는 화면에 보이는 데만 쓴다.
        done은 한 번의 판정(decide) 안에서 같은 엔진 입력의 결과를 다시 쓰는 그릇이다."""
        notice, table, _, complete = self.reads[k]
        if self.award and complete and not any(t for t, _ in table):
            return BASIC, ["공고가 요구하는 공적을 갖췄는지 확인"], []
        if not table:
            return ASK, ["신청 대상을 읽지 못함"], []
        tracks = [t for t, _ in table]
        done = {} if done is None else done
        if id(notice) not in done:
            done[id(notice)] = {c.cond_id: c for c in ev.evaluate_notice(notice, p, label_eval.rg(), today=self.today)["conditions"]} if notice else {}
        got = done[id(notice)]

        home = {p.region, *label_eval.rg().ancestors(p.region)} if p.region else set()

        def away(i: str) -> bool:  # 신청자는 소재지를 하나만 적으므로 다른 지역에 공장이 있는지 모른다(사용자 결정 2026-12-27)
            return got[i].attribute == "region" and got[i].status == ev.UNSAT and self.site_counts(got[i].evidence)

        def note(i: str) -> str:
            if i[0] == "#":
                return REGISTERED_NOTE
            if i[0] == "+":
                return HOLDS_NOTE
            return BRANCH_NOTE if i in got and away(i) else title_note(i[1:].split("|"), p) if i[0] == "@" else i[1:] if i[0] in "?!~" else got[i].reason if i in got else i

        def other_trade(i: str) -> bool:
            """업종을 정한 문구인데 신청자의 업종을 모르거나, 넣은 업종이 거기에 드는지 분명하지 않다."""
            if i[0] in "?~" and (OPEN_LIST.search(i[1:]) and i[1:].rstrip(" )등").endswith("기타") and not SHOWN.match(i[1:]) or JOINS.fullmatch(i[1:].strip()) and not industries.named(i[1:])):
                return False
            if i[0] == "?" and (whole := self.after.get(" ".join(i[1:].split()))):
                i = "?" + whole
            code, mine = (p.sme_facts or {}).get("main_industry_ksic"), self.trades.get(i[1:])
            picked = None if self.asked else p.industry_sectors
            if i[0] == "?" and not mine:
                plain = NOT_TRADE.sub(" ", i[1:]) if self.tech_only else TECH.sub(" ", NOT_TRADE.sub(" ", i[1:]))  # '기술기반 창업'은 공고가 업종으로 가른다고 밝혔을 때만 업종이다
                if plain != i[1:]:
                    plain = " ".join(plain.split())
                    return industries.required(plain) and not industries.fits(code, picked, plain)
            if i[0] not in "?~" or i[0] == "~" and mine is None and not SHOWN.match(i[1:]) and not self.field_of(i[1:]) or not industries.on() or OWN_MAKE.fullmatch(i[1:].strip()):
                return False
            if self.award or i[0] == "?" and (merit := MERIT.search(i)) and not industries.named(i[merit.end():]):  # '지역경제에 기여한 식품 제조기업'은 뒤에 업종이 따로 있다
                return False
            if i[0] == "?" and OWN_MAKE_LONG.search(i) and set(industries.named(i[1:])) <= {"manufacturing"}:
                return False
            if mine is None and SHOWN.match(i[1:]):
                return True
            if mine is not None:  # AI 표시가 낱말 규칙보다 먼저다. AI가 업종 조건이 아니라고 한 문구는 규칙으로 한 번 더 본다
                return not (set(mine) & set(p.industry_sectors or []) or any(industries.fits(code, None, name) for name in mine))
            if self.field_of(i[1:]):
                return not industries.fits(code, picked, i[1:])
            return industries.required(i[1:]) and not industries.fits(code, picked, i[1:])

        def lacks(i: str) -> bool:
            """직접 확인할 조건 가운데 이용자가 적은 값과 맞대 볼 수 있는 것이 맞지 않거나 비어 있다. 탈락으로 확정하지는 않는다."""
            if i[0] != "?":
                return False
            if BY_HEAD.search(i) or BODIES_ONLY.fullmatch(i[1:].strip()) and not any(x in i for x in p.applicant_type or []):
                return True
            if PARTNER.search(i) or STAGED.search(i) or PICKED.search(i) or self.tech_only and TECH.search(i) or RUNNING.search(i) and p.pre_founder is True:
                return True
            return SOLO.search(i) is not None and p.employees != 0 or LAB.search(i) is not None and not NOT_LAB.search(i) and "기업부설연구소" not in (p.certifications or [])

        def refused(i: str) -> bool:
            """입력한 값만으로 이 조건에 맞지 않는 것이 분명하다(`_firm`)."""
            kind = self.firm.get(i)
            if kind == "since":
                return p.pre_founder is True
            if kind == "only":
                return p.pre_founder is False
            return kind == "cap" and got[i].status == ev.UNSAT and (got[i].attribute != "revenue" or p.pre_founder is not True)

        def state(i: str) -> str:
            if i[0] == "~":  # '다이캐스팅 부품 관련 수요기업'처럼 희망 문구가 업종도 정하면(AI 표시) 업종은 지금 갖춰야 한다(2026-12-29)
                return ev.UNK if other_trade(i) or STAGED.search(i) else WISH
            if i[0] == "#":
                return ev.UNSAT if p.pre_founder is True else SKIP
            if i[0] == "+":
                return ev.UNK if p.pre_founder is True else SKIP
            if i[0] == "@":  # 본문에는 지역 제한이 없다. 다르면 탈락도 통과도 아니고 확인 필요다(사용자 결정 2026-12-24)
                return ev.SAT if home & set(i[1:].split("|")) else ev.UNK
            if i[0] == "?" and not self.founders and p.pre_founder is True and RUNNING.search(i):  # '3개월 이상 영업 중'
                return ev.UNSAT
            if i[0] == "?" and (due := opened(i, self.today)):
                if p.pre_founder is True:
                    return ev.UNK if self.founders else ev.UNSAT
                if start := ev._as_date(p.business_start_date):  # 개업일을 넣었으면 날짜끼리 바로 맞댄다(2026-12-31)
                    days = (self.today - start).days / 365.25
                    if days > due[1] if due[0] else days < due[1]:
                        return ev.UNSAT
                elif p.business_age_years is not None:  # 업력만 넣었으면 반년 단위라 경계에서는 정하지 않는다
                    if abs(p.business_age_years - due[1]) < ev.BOUNDARY_YEARS:
                        return ev.UNK
                    if p.business_age_years > due[1] if due[0] else p.business_age_years < due[1]:
                        return ev.UNSAT
            if i[0] in "?!":
                moved = HOME.search(i) and clash(ev.CondResult(i, "applicant_address", ev.UNK, "hard", "", i[1:]), p)  # 대표자 주소가 다른 지역
                if other_trade(i) or lacks(i):
                    return ev.UNK  # 업종을 모르면 기본 조건 충족이 아니라 확인 필요다(사용자 결정 2026-12-28)
                return GUIDE if i[0] == "?" and not moved else ev.UNK
            c = got.get(i)
            if c is None:
                return ev.UNK
            if refused(i):
                return ev.UNSAT
            if away(i) or c.status == ev.UNSAT and c.strength != "hard" and c.attribute != "region":  # 유형·인증·인원은 입력이 덜 됐을 수 있어 탈락으로 확정하지 않는다
                return ev.UNK
            if i in self.small and c.status == ev.SAT and (p.employees or 0) >= 5 and p.industry_sectors and not set(p.industry_sectors) - FIVE_ONLY:
                return ev.UNK  # 음식점·도소매만 고른 회사의 소상공인 기준은 5인 미만이다. 10인 미만으로 통과시키지 않는다(2026-12-31)
            return GUIDE if c.status == ev.UNK and "중소기업 예정" in c.reason else c.status
        each = [[state(i) for i in t] for t in tracks]
        wished = False
        s = [track_state(x) for x in each]

        def shown(ns: list[int]) -> list[dict]:
            seen = {i: y for n in ns for i, y in zip(tracks[n], each[n]) if y != SKIP and (y != WISH or wished)}
            return [{"id": i, "status": ev.UNK if y in (GUIDE, WISH) else y, "check": y in (GUIDE, WISH), "attribute": got[i].attribute if i in got else "region" if i[0] == "@" else "industry" if y == ev.UNK and other_trade(i) else "other",
                     "reason": note(i), "evidence": got[i].evidence if i in got else "" if i[0] == "@" else i[1:], "path": got[i].path if i in got else None} for i, y in seen.items()]
        if ev.SAT in s:
            passed = [n for n, v in enumerate(s) if v == ev.SAT]
            best = next((n for n in passed if ev.SAT in each[n] or WISH not in each[n]), None)
            if best is None:  # '~ 부품 관련 수요기업'처럼 앞으로의 일만 적힌 갈래: 확인한 것이 없으므로 그 문구를 직접 확인하게 한다(2026-12-27)
                wished = True
                return BASIC, [note(i) for i, y in zip(tracks[passed[0]], each[passed[0]]) if y != SKIP], shown(passed[:1])
            return (*((OK, []) if complete else (BASIC, ["공고 원문에서 다른 조건이 더 있는지 확인"])), shown([best]))
        off = any(got[i].status == ev.UNSAT for t in tracks for i in t if i in got) or any(y == ev.UNSAT for x in each for y in x)  # 인원·유형처럼 탈락으로 확정하지 않은 어긋남도 센다
        for j, ((t, n), x, v) in enumerate(zip(table, each, s)):  # 다른 갈래가 어긋났으면, 제 조건이 하나도 확인되지 않은 예외 갈래만으로는 통과시키지 않는다
            if v == GUIDE and (ev.SAT in x[n:] or not off or any(i in got and y == GUIDE for i, y in zip(t[n:], x[n:])) or [i[1:].strip() for i in t[n:]] == ["기타"] or any(i[0] == "~" and MOVE.search(i) for i in t[n:])):
                return BASIC, [note(i) for i, y in zip(t, x) if y == GUIDE], shown([j])
        shut = [any(y == ev.UNSAT and (self.firm.get(i) in ("cap", "only") or i[0] == "?" and opened(i, self.today)) for i, y in zip(t if len(table) == 1 else t[:n], x)) for (t, n), x in zip(table, each)]  # 모두에게 요구하는 조건이 분명히 어긋났다
        far = [any(y == ev.UNSAT and i in got and got[i].attribute == "region" for i, y in zip(t, x)) for t, x in zip(tracks, each)]
        if all(v == ev.UNSAT for v in s) and (complete or all(f or z for f, z in zip(far, shut))):  # 대상을 다 읽지 못했으면 지역이 다르거나 모두에게 요구하는 조건이 분명히 어긋날 때만 탈락으로 본다
            return BAD, [note(i) for t, x in zip(tracks, each) for i, y in zip(t, x) if y == ev.UNSAT], shown(range(len(tracks)))
        return ASK, [note(i) for t, x in zip(tracks, each) for i, y in zip(t, x) if y in (ev.UNK, GUIDE)], shown(range(len(tracks)))

    def verdict(self, p: ev.Profile) -> tuple[str, list[str]]:
        return self.decide(p)[:2]

    def decide(self, p: ev.Profile) -> tuple[str, list[str], list[tuple]]:
        """(결론, 까닭, 표마다의 look 결과). 화면에 쓸 look을 다시 계산하지 않게 함께 준다."""
        done: dict = {}
        looks = [self.look(k, p, done) for k in range(len(self.reads))]
        return (*self._vote([x[:2] for x in looks], p), looks)

    def _vote(self, said: list[tuple[str, list[str]]], p: ev.Profile) -> tuple[str, list[str]]:
        """세 벌이 모두 같을 때만 '미충족'과 '조건 충족'을 낸다. 두 벌이 통과이고 미충족이 없으면 '기본 조건 충족'."""
        v = [x for x, _ in said]
        if all(x == BAD for x in v):
            return said[0]
        if BAD in v or sum(x in (OK, BASIC) for x in v) < 2:
            return ASK, next((w for x, w in said if x == ASK), ["읽을 때마다 결과가 다름"])
        home = {p.region, *label_eval.rg().ancestors(p.region)} if p.region else set()
        if self.title and self.title not in home and not self.placed:
            return ASK, [title_note([self.title], p)]
        if all(x == OK for x in v):
            return OK, []
        return BASIC, next((w for x, w in said if x == BASIC), ["세 번 읽은 결과가 서로 달라 신청 대상을 공고에서 확인"])


def judges(rows: list[dict], today: date | None = None) -> tuple[dict[str, Judge], int]:
    """({공고: 판정기}, 만들지 못한 수). 표를 엔진 입력으로 바꾸는 일은 임시 파일을 쓰므로 공고마다 하지 않고 읽은 차례별로 한 번에 한다."""
    out, failed, parsed = {}, 0, {}
    for r in rows:
        try:
            parsed[r["notice_id"]] = [_parse(r, t) for t in _share_region(r, r["tables"])]
        except Exception:  # noqa: BLE001 — 한 공고의 표가 깨져도 나머지는 쓴다
            failed += 1
    good = [r for r in rows if r["notice_id"] in parsed]
    try:
        golds = [mc.engine_input([_full(r, x[k][0]) for r in good if k < len(x := parsed[r["notice_id"]]) and x[k][0]], True)
                 for k in range(max(map(len, parsed.values()), default=0))]
    except Exception:  # noqa: BLE001 — 한꺼번에 못 바꾸면 공고마다 바꾼다
        golds = []
    for r in good:
        nid = r["notice_id"]
        try:
            ready = [(*x, golds[k].get(nid) if k < len(golds) else None) for k, x in enumerate(parsed[nid])]
            out[nid] = Judge(r, r["tables"], today, ready)
        except Exception:  # noqa: BLE001
            failed += 1
    return out, failed
