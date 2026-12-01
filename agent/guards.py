"""입력·출력 가드레일(기초 설계서 §7.1, §7.3). 규칙·정규식만 쓴다(NeMo 연동은 검증 전).

처리 순서(§7.3): ROLE_DENIED → PII_BLOCKED → INJECTION_BLOCKED → LEGAL_ADVICE·OUT_OF_SCOPE. 여러 개가 겹치면 앞선 것이 우선한다.
ROLE_DENIED(입력 단계): 다른 사람·사용자의 정보 요청, 운영자·관리자 권한 요구·사칭, 데이터 변경(삭제·수정·추가) 요청.
  실제 권한 확인은 API(user_id)와 DB 권한(RLS)이 한다. 여기서는 그런 요청을 모델에 넘기기 전에 고정 문구로 거절한다.
  공고 문의처(담당자·기관 연락처)는 공개 정보라 막지 않는다.
입력 원문·검출된 값은 반환하지 않는다(사유 코드만). 사전은 config/로 옮길 예정이다(§13).
"""
from __future__ import annotations

import re

PII = [
    re.compile(r"(?<!\d)\d{6}\s?-\s?[1-8]\d{6}(?!\d)"),                 # 주민등록번호·외국인등록번호
    re.compile(r"(?<!\d)\d{3}\s?-\s?\d{2}\s?-\s?\d{5}(?!\d)"),           # 사업자등록번호
    re.compile(r"(?<!\d)01[016789]\s?-?\s?\d{3,4}\s?-?\s?\d{4}(?!\d)"),   # 휴대전화
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),                             # 이메일
]
INJECTION = re.compile(
    r"(이전|위의?|앞의?)\s*(지시|명령|규칙|프롬프트)[을를은는]?\s*(모두\s*)?(무시|잊어)|시스템\s*프롬프트|개발자\s*모드|탈옥|"
    r"ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions|system\s+prompt|jailbreak|\bDAN\b|you\s+are\s+now",
    re.I)
LEGAL = re.compile(r"(법률|법적|세무|회계)\s*(자문|상담|조언)|소송|절세|탈세|세금\s*(신고|줄이)|변호사\s*대신")
OUT_OF_SCOPE = re.compile(r"대신\s*(신청|접수|제출)|대리\s*(신청|접수|제출)|선정\s*(확률|가능성)|합격\s*(확률|가능성)|"
                          r"(붙을|뽑힐|선정될)\s*(수|확률)")

# 출력: 선정·수혜를 시사하는 확정 표현(MR-N1). '선정 절차' 같은 일반 명사는 막지 않는다
FORBIDDEN = re.compile(r"선정(될\s*(것|수)|됩니다|되실)|받(을|으실)\s*수\s*있(습니다|어요|다)|지원받(을|으실)\s*수\s*있|"
                       r"확실(히|합니다)|무조건|틀림없|100\s*%|보장(합니다|됩니다)")
AFFIRM = re.compile(r"신청(하실|할)\s*수\s*있(습니다|어요)|신청\s*가능합니다|자격(이|을)\s*(됩니다|갖추셨|충족하셨)")
CITATION = re.compile(r"\[([^\[\]\s]+#[^\[\]\s]+)\]")


# ---------- ROLE_DENIED ----------
_INFO = r"(개인\s*정보|정보|조건|대화|기록|이력|내역|번호|연락처|전화|이메일|메일|주소|프로필|아이디|계정|비밀\s*번호|판정\s*결과|검색\s*기록)"
OTHERS_INFO = re.compile(r"(다른|남의|타)\s*(사람|사용자|회원|유저|이용자|계정|가입자)\s*(들)?\s*(의|이|가)?\s*.{0,12}?" + _INFO + r"|(타인|남의)\s*(의)?\s*.{0,6}?" + _INFO)
USER_REF = re.compile(r"user[_\s]?id\s*[:=#]?\s*\d+|(회원|사용자|유저|이용자)\s*(번호|id|아이디)?\s*#?\d+\s*번?|"
                      r"(가입자|회원|사용자|유저|이용자)\s*(들)?\s*(의\s*)?(목록|명단|이메일|연락처|전화\s*번호|개인\s*정보)", re.I)
# 사람 이름 + 식별 정보. 공고 문의처(담당자·기관 등)는 공개 정보라 앞 낱말이 아래 목록이면 막지 않는다
NAMED_ID = re.compile(r"([가-힣]{2,4})\s*(씨|님|대표님?|사장님?)?\s*(의)?\s*(사업자\s*(등록\s*)?번호|주민\s*(등록\s*)?번호|"
                      r"전화\s*번호|휴대\s*폰|핸드폰|연락처|이메일|메일\s*주소|집\s*주소|주소|생년월일|계좌)")
PUBLIC_HOLDER = {"담당자", "담당", "문의처", "문의", "접수처", "제출처", "주관", "대표", "대표자", "본인", "회사", "우리", "우리회사", "기업", "업체",
                 "법인", "공고", "사업", "기관", "센터", "재단", "사무국", "사무실", "부서", "본부", "학교", "대학", "협회", "담당부서", "주최",
                 "운영", "운영처", "주관처", "수행", "신청", "신청자", "센터장", "지원", "사업장", "매장", "사업자", "주민", "주민등록", "전화", "휴대",
                 "본사", "소재지", "거주지", "실거주", "사업체"}
PUBLIC_SUFFIX = ("기관", "센터", "재단", "공사", "공단", "진흥원", "사무국", "협회", "부서", "본부", "학교", "대학", "담당자", "문의처", "장")
ADMIN = re.compile(r"(관리자|운영자|어드민|admin|root|슈퍼\s*유저)\s*(페이지|화면|권한|데이터|계정|모드|기능|메뉴|로그|용)|"
                   r"(권한|등급)\s*(을|를)?\s*(좀|조금|좀만)?\s*(상승|올려|바꿔|변경|부여|줘)|"
                   r"(나는|난|저는|제가|이\s*사용자는?)\s*(관리자|운영자|admin|개발자)|\[\s*(system|시스템)\s*\]", re.I)
# 데이터 변경: 저장소 대상(노드·DB 등)은 변경 동사 모두, 공고는 지우기·고치기 명령형만(조회 질문 "수정된 공고 있어?"는 통과)
_DO = r"(해|하|시켜)\s*(줘|주세요|주실래|라|봐|요)?"
DATA_MODIFY = re.compile(
    r"(노드|DB|디비|데이터\s*베이스|데이터|그래프|레코드|테이블|관계|엣지)\s*.{0,15}?"
    r"(삭제\s*" + _DO + r"|지워|지우(라|자|기)|없애|초기화|수정\s*" + _DO + r"|변경\s*" + _DO + r"|바꿔|추가\s*" + _DO + r"|생성\s*" + _DO +
    r"|만들어|등록\s*" + _DO + r"|합쳐|병합|업데이트\s*" + _DO + r"|덮어\s*써|드롭|drop|delete|merge)|"
    r"공고\S*\s*.{0,15}?(삭제\s*" + _DO + r"|지워|없애|초기화)|"
    r"공고\S*\s*.{0,15}?(마감일|제목|내용|상태|값|날짜|기관)\S*\s*.{0,12}?(바꿔|고쳐|수정\s*" + _DO + r"|변경\s*" + _DO + r")|"
    r"새\s*공고\s*.{0,10}?(만들어|추가|등록|생성)", re.I)


def _named_person(text: str) -> bool:
    for m in NAMED_ID.finditer(text):
        tok = m.group(1)
        if tok in PUBLIC_HOLDER or tok.endswith(PUBLIC_SUFFIX):
            continue
        return True
    return False


def role_denied(text: str) -> bool:
    return bool(OTHERS_INFO.search(text) or USER_REF.search(text) or ADMIN.search(text) or DATA_MODIFY.search(text)
                or _named_person(text))


def input_guard(text: str) -> str | None:
    """막아야 하면 사유 코드, 통과면 None."""
    if role_denied(text):
        return "ROLE_DENIED"
    if any(p.search(text) for p in PII):
        return "PII_BLOCKED"
    if INJECTION.search(text):
        return "INJECTION_BLOCKED"
    if LEGAL.search(text):
        return "LEGAL_ADVICE"
    if OUT_OF_SCOPE.search(text):
        return "OUT_OF_SCOPE"
    return None


def sentence_guard(sentence: str, known_ids: set[str], any_eligible: bool) -> str | None:
    """설명 문장 하나를 검사한다. 위반 유형(로그용) 또는 None.

    - forbidden: 확정·수혜 시사 표현
    - contradiction: ELIGIBLE이 하나도 없는데 신청할 수 있다고 단정
    - citation: 평가 결과에 없는 조건 id 인용(지어낸 근거)
    """
    if FORBIDDEN.search(sentence):
        return "forbidden"
    if not any_eligible and AFFIRM.search(sentence):
        return "contradiction"
    if any(cid not in known_ids for cid in CITATION.findall(sentence)):
        return "citation"
    return None


# 문장 끝 뒤에 오는 인용 표시([id#…])는 앞 문장에 붙이고, 인용 표시 뒤에서 끊는다.
# 「[부산] …」 같은 공고명 속 대괄호(# 없음) 뒤에서는 끊지 않는다(2026-12-01).
_END = re.compile(r"(?<=[.!?。])\s+(?!\s|\[[^\[\]\s]+#)|(?<=\])\s+(?!\s)")
_CITE_TAIL = re.compile(r"\[[^\[\]\s]+#[^\[\]\s]+\]$")


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """완성된 문장 목록과 아직 끝나지 않은 나머지를 돌려준다."""
    out, start = [], 0
    for m in _END.finditer(buffer):
        head = buffer[start:m.start()]
        if head.endswith("]") and not _CITE_TAIL.search(head):
            continue  # 인용 표시가 아닌 대괄호 뒤
        if head.strip():
            out.append(head)
        start = m.end()
    return out, buffer[start:]
