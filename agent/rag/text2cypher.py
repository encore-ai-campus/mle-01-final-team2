"""텍스트 → Cypher 조회(멀티홉 그래프 검색). 템플릿 쿼리로 못 받는 질문의 대비책이다.

  generate(모델이 쿼리 작성) → validate(코드 검사) ─ 통과 → run(Neo4j 읽기 전용 실행) → finalize
                                                └ 거부 → 사유를 붙여 1회 다시 작성 → 또 거부면 finalize(held)

막는 층(설계서 §9 안전 "실행 레일"):
  ① 프롬프트: 조회 절만 쓰게 한다(CYPHER_SYSTEM)
  ② 코드 검사: validate_cypher. 모델 출력이 ①을 어겨도 여기서 막는다. 항상 같은 결과를 내도록 정규식·규칙만 쓴다
     (쓰기 절·우회 문법·긴 경로·관계 개수·큰 range()·끊긴 패턴(카테시안 곱))
  ③ 실행: Neo4jGraphRepository.read_cypher(READ_ACCESS 세션 + 서버 시간 제한). READ_ACCESS는 권한 강제가 아니므로 별도 읽기 전용 DB 권한이 필요하다
입력 레일(NeMo 등)은 사용자 문장을 보는 별도 층이다. 여기는 모델이 만든 쿼리를 실행 직전에 본다.
"""
from __future__ import annotations

import asyncio
import logging
import operator
import re
from itertools import pairwise
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from ..llm import AllProvidersFailed, LLMError, LLMRouter
from ..llm.router import llm_call_context
from .cypher_scope import scope_current_notices
from .org_names import SIDO, OrgNames, find_orgs, org_spans

log = logging.getLogger("jiwongak.text2cypher")

PROMPT_VERSION = "text2cypher-v0.11"
MAX_ROWS = 50          # 결과 행 상한. LIMIT이 없으면 붙이고, 더 크면 거부한다
MAX_HOPS = 3           # 가변 길이 경로 상한(*1..3). 저장소의 MAX_HOPS와 같다
MAX_RELS = 8           # 패턴 하나(쉼표로 나뉜 한 덩어리)의 관계 개수 상한. 고정 길이 체인을 길게 늘어놓는 것 방지
MAX_RELS_TOTAL = 16    # 쿼리 전체의 관계 개수 상한
MAX_RANGE = 1000       # range() 상한(큰 UNWIND로 행 폭증 방지)
MAX_CHARS = 3000       # 쿼리 길이 상한
MAX_ATTEMPTS = 2       # 첫 작성 + 거부 사유를 붙인 재작성 1회

# v0.2: v0.1 평가에서 틀린 원인(값 표기·속성 과다 필터·SUCCEEDED_BY 누락)을 고쳤다. 값 목록은 Aura 적재본(2026-12-01)에서 읽었다.
# v0.3(2026-12-02): 정의·근거 법령 경로. 정의가 상위 개념에만 붙은 개념(소기업·중기업 → 중소기업)에서 IS_A를 건너뛰어 0건,
#   조문(LawArticle)·별표(LawAppendix) 두 갈래 중 한쪽만 찾던 오류(규칙 13, 예시 교체). 서비스 실호출에서 3회 연속 0건이 나와 고쳤다.
# v0.11(2026-12-28): 처음 보는 질문 48개에서 0.556이 나와 틀린 원인을 고쳤다(EVAL_그래프질의_새질문_20261228.md).
#   지시문: 시도 전체를 물으면 시도 자신도 넣기(규칙 16), 지역 소속의 방향(규칙 18·예시), 법에서 개념을 거꾸로 찾기(규칙 19·예시), 기관(규칙 20).
#   모집 중 조건은 scope_current_notices가 항상 붙이므로 지시문과 예시에서 뺐다. 모델 서버의 한도(입력+출력 4,096토큰)를 넘으면 답이 잘린다.
#   코드: 기관 줄임말(org_names), 시도까지 붙은 지역 이름의 칸, DISTINCT 뒤 정렬 오류, 안전 검사가 IN 목록과 count(n)을 막던 것.
# v0.10(2026-12-23): 행정구역 개편 예시. SUCCEEDED_BY를 못 쓰게 하면서(규칙 13) 예시는 WITHIN(상위 지역)으로 답하라고 해, 9B가 개편 질문마다
#   엉뚱한 조회로 0건을 냈다. 개편 전후를 묻는 질문은 NONE으로 바꾸고 규칙 17을 더했다.
# v0.9(2026-12-15 4차): 분야 이름 가운뎃점을 코드에서 ㆍ로 맞춤(fix_category_dots), 시도 안 시군 예시(평가에 없는 전라남도),
#   스키마에 없는 속성 정렬 → NONE 예시(평가에 없는 '조회수'). 정답지는 손대지 않음.
# v0.8(2026-12-15): 로컬 모델 평가 뒤 일반 규칙 보강. 지원 분야(SupportCategory)를 Concept로 찾던 오류(규칙 15, 예시 추가),
#   시도 안의 시군구 조건(규칙 16), 스키마에 없는 속성으로 정렬·필터(규칙 3). 평가 문항의 문장·대상·분야는 예시에 쓰지 않았다.
# v0.7(2026-12-14): 법령 이름으로 공고 찾기. OPTIONAL MATCH 뒤 WHERE로 법령을 걸러 무관한 공고 50건이 나오던 운영 오류(규칙 14, 예시 추가).
#   코드 검사에도 OPTIONAL_WHERE_NOOP를 더해, 같은 꼴은 거부하고 사유를 붙여 다시 쓰게 한다.
CYPHER_SYSTEM = f"""너는 정부지원사업 공고 그래프(Neo4j)에서 질문에 답할 자료를 찾는 Cypher **조회** 쿼리를 쓴다.

규칙:
1. 조회 쿼리 하나만 출력한다. 설명·주석·여러 쿼리를 쓰지 않는다. ```cypher 코드 블록 하나에 담는다.
2. MATCH 또는 OPTIONAL MATCH로 시작하고 RETURN으로 끝낸다. 쓸 수 있는 절: MATCH, OPTIONAL MATCH, WHERE, WITH, RETURN, ORDER BY, LIMIT, DISTINCT.
3. 데이터를 바꾸거나 관리하는 절은 절대 쓰지 않는다: CREATE, MERGE, DELETE, DETACH, SET, REMOVE, DROP, CALL, LOAD CSV, FOREACH, UNION, USE.
   질문이 데이터 추가·수정·삭제를 요구하거나, 아래 스키마로 답할 수 없으면 NONE 한 단어만 출력한다.
   스키마에 없는 속성으로 정렬하거나 거르라는 질문도 NONE이다(있는 속성으로 바꿔 대충 답하지 않는다).
4. 항상 LIMIT {MAX_ROWS} 이하를 붙인다. 가변 길이 경로는 *0..{MAX_HOPS} 또는 *1..{MAX_HOPS}까지만 쓴다(상한 없는 * 금지).
   여러 패턴은 반드시 변수를 공유해 이어지게 쓴다(서로 연결 안 된 패턴을 쉼표로 나열하지 않는다).
5. 아래 스키마의 라벨·관계·속성만 쓴다. 노드 전체가 아니라 필요한 속성만 AS 별칭으로 돌려준다.
6. [상황]에 보고 있는 공고가 있으면 그 공고는 $notice_id 파라미터로 가리킨다. 오늘 날짜('YYYY-MM-DD')는 $today 파라미터다.
   다른 파라미터는 쓰지 않는다. 값은 작은따옴표 문자열로 쓴다.
7. 모집 중인지 거르는 조건(is_open, deadline)은 코드가 실행 전에 붙이므로 쓰지 않는다. 특정 날짜 이전·이후 마감을 물을 때만 deadline을 쓴다.
8. 특정 사람·회사·지역이 신청 대상이 "되는지" 묻는 자격 질문(예: "34살이면 되는 공고", "성남시 사람도 되는 공고", "직원 10명인데 대상이야?")은
   NONE을 출력한다. 나이·업력은 Condition.value 안의 JSON이고 지역 포함은 방향을 틀리기 쉬워서 자격 판정이 맡는다.
   "지역 조건이 대전인 공고"처럼 조건 값 자체를 찾는 질문은 조회한다.
   "예비창업자가 갈 수 있는 공고"처럼 나이·숫자 없이 대상 유형(개념) 이름으로 찾는 질문도 조회한다(규칙 10).
9. 공고 본문 내용(제출 서류, 지원 금액, 신청 방법, 일정 등)은 그래프에 없다. NONE을 출력한다.
10. 개념(대상 유형·인증·업종)으로 공고를 찾을 때는 k.name만 거른다. c.attribute나 k.scheme으로 더 좁히지 않는다.
    같은 개념이 applicant_type·business_type·certification 등 여러 속성으로 걸려 있어서, 속성을 붙이면 빠진다.
    다만 "이 공고 지역 조건"처럼 속성 종류 자체를 묻는 질문은 c.attribute로 거른다.
11. 값은 아래 목록의 표기 그대로 쓴다. 사용자가 줄여 말해도 정식 이름으로 바꾼다(대전→'대전광역시', 충북→'충청북도', 경남→'경상남도').
    목록에 없는 말은 CONTAINS로 찾는다.
12. 여러 조건(지역 + 대상 유형 등)은 조건마다 MATCH 절을 따로 써서 같은 n에 이어 붙인다(쉼표로 한 MATCH에 넣지 않는다).
    한 MATCH 안에서는 같은 관계를 두 번 지날 수 없어서, 두 조건이 같은 Requirement에 있으면 0건이 된다.
    OPTIONAL MATCH 뒤의 WHERE는 그 OPTIONAL MATCH만 거르므로, 결과를 거를 때는 MATCH 쪽 WHERE에 쓴다.
13. 개념의 정의·근거 법령을 찾을 때는 항상 -[:IS_A*0..2]->로 상위 개념까지 올라간 뒤 DEFINED_BY를 찾는다.
    정의는 상위 개념에만 붙어 있는 경우가 많다(소기업·중기업은 중소기업의 정의를 쓴다).
    CITES_LAW 대상은 조문과 별표로 나누어 각각 라벨을 붙인다. 검수 상태가 확인되지 않은 SUCCEEDED_BY는 사용하지 않는다.
14. 법령 이름으로 공고를 찾을 때는(예: "중소기업기본법을 근거로 하는 공고") OPTIONAL MATCH로 법령을 붙인 뒤 WHERE로 거르지 않는다.
    그 WHERE는 OPTIONAL MATCH만 걸러서 법령과 무관한 공고가 모두 남는다. MATCH 한 줄로 (x)-[:PART_OF]->(l:ExternalLaw {{name: '…'}})까지 잇는다.
    이때 조문·별표 노드는 라벨 없이 (x)로 둔다(둘 다 찾는다).
15. "○○ 분야 공고"의 ○○가 아래 SupportCategory 이름이면 Concept가 아니라 (n)-[:IN_SUPPORT_CATEGORY]->(:SupportCategory {{name: '…'}})로 찾는다.
    대상 유형(개념)과 분야를 함께 물으면 대상 유형은 Condition-ABOUT 경로로, 분야는 IN_SUPPORT_CATEGORY로 MATCH를 따로 쓴다.
16. "○○도 안의 시군(구)가 조건인 공고"처럼 시도 아래 지역을 묻는 질문은 (r:Region)-[:WITHIN*1..2]->(:Region {{name: '시도 정식 이름'}})로 잇는다.
    시도 전체 공고와 시군구 공고를 함께 찾으라고 하면 시도 자신도 들어가게 *0..2로 쓴다.
17. 행정구역이 개편·통합·분리돼 어디로 바뀌었는지 묻는 질문은 NONE이다. 개편 전후 관계는 스키마에 없고, WITHIN은 개편이 아니라 상위 지역이다.
18. 지역 소속은 방향을 지킨다. 아래 지역이 왼쪽이다: (r:Region {{level: 'SIGUNGU'}})-[:WITHIN]->(시도), (r:Region)-[:MEMBER_OF]->(권역). 시도에는 MEMBER_OF를 쓰지 않는다.
    '어느 시도에 속해?'는 오른쪽을, '그 시도에 있는 시군은?'과 '그 권역에 드는 시도는?'은 왼쪽을 돌려준다.
19. 법 이름은 Concept가 아니라 ExternalLaw.name이다. 그 법이 정의하는 대상을 물으면 (k:Concept)에서 ExternalLaw까지 MATCH 한 줄로 잇고 k.name을 돌려준다.
    별표를 물으면 LawAppendix의 title을 돌려준다.
20. 공고를 낸(올린·공고한) 기관은 ANNOUNCED_BY, 맡아서 수행·운영·집행·주관·취급·담당하는 기관은 EXECUTED_BY다. 기관 이름은 Region이나 source_system에서 찾지 않는다.
    [기관 이름]에 정식 이름이 있으면 그대로 쓴다. '회사'·'업체'·'기업'이라는 말만으로 대상 유형 조건을 붙이지 않는다.

스키마(노드와 주요 속성):
- Notice: notice_id, title, source_system(BIZINFO·KSTARTUP·SMES24=중소벤처24), deadline, is_open(모집 중 true), apply_status_kind, detail_url
- Requirement: req_id, kind, logic
- Condition: cond_id, attribute(applicant_type·business_type·certification·industry·region·founder_age·business_age 등), operator, value(JSON 문자열), strength
- Concept: concept_id, name, scheme, full_name, level
- Region: concept_id, name, full_name, level (지역 개념. Concept이기도 하다)
- Definition: def_id, term, needs_review
- LawArticle: article_id, article_no, article_title / LawAppendix: appendix_id, title / ExternalLaw: law_id, name, source_url
- Organization: org_id, name / SupportCategory: category_id, name

관계:
- (Notice)-[:HAS_REQUIREMENT]->(Requirement)-[:HAS_CONDITION]->(Condition)-[:ABOUT]->(Concept)
- (Notice)-[:ANNOUNCED_BY]->(Organization)  공고 기관 / (Notice)-[:EXECUTED_BY]->(Organization)  수행 기관
- (Notice)-[:IN_SUPPORT_CATEGORY]->(SupportCategory)
- (Region)-[:WITHIN]->(Region)  행정 계층: GU → SIGUNGU → SIDO → NATIONWIDE
- (Region)-[:MEMBER_OF]->(Region)  권역 묶음(GROUP: 경상권 등)
- (Concept)-[:IS_A]->(Concept)  상위 개념(소기업·중기업 → 중소기업)
- (Concept)-[:DEFINED_BY]->(Definition)-[:CITES_LAW]->(LawArticle|LawAppendix)-[:PART_OF]->(ExternalLaw)

값 목록:
- Region.level: 'NATIONWIDE'(전국), 'SIDO'(시도), 'SIGUNGU'(시군구), 'GU'(자치구가 아닌 구), 'GROUP'(권역)
- 시도 name: 서울특별시, 부산광역시, 대구광역시, 인천광역시, 광주광역시, 대전광역시, 울산광역시, 세종특별자치시, 경기도,
  강원특별자치도, 충청북도, 충청남도, 전북특별자치도, 전라남도, 경상북도, 경상남도, 제주특별자치도, 전남광주통합특별시
- 시군구 name은 겹친다(중구·동구·서구 등). 시도와 함께 말하면 full_name으로 찾는다(예: full_name = '인천광역시 중구').
- Concept.scheme과 name:
    'APPLICANT_TYPE': 중소기업, 소기업, 중기업, 소상공인, 중견기업, 창업기업, 초기창업기업, 예비창업자, 재창업기업, 협동조합,
                      1인 창조기업, 개인사업자, 법인, 일반인, 대학생, 청소년, 대학, 연구기관, 일반기업, 어업인, 농업인, 중소기업협동조합
    'CERTIFICATION': 벤처기업, 사회적기업, 여성기업, 장애인기업, 이노비즈, 메인비즈, 소상공인확인, 마을기업, 자활기업, 연구소기업, 기업부설연구소
    'SPECIAL_GROUP': 청년, 중장년
    'INDUSTRY': 제조업, 정보통신산업, 지식기반산업, 핀테크, 바이오·헬스, AI·빅데이터, 반도체, 로보틱스, 게임·e스포츠 등
- SupportCategory.name(가운뎃점은 'ㆍ'): 경영, 글로벌, 금융, 기술, 기술개발(R&D), 기타, 내수, 멘토링ㆍ컨설팅ㆍ교육, 사업화, 수출,
  시설ㆍ공간ㆍ보육, 융자ㆍ보증, 인력, 정책자금, 창업, 창업교육, 판로ㆍ해외진출, 행사ㆍ네트워크

예시:
질문: 이 공고랑 같은 기관에서 낸 다른 공고 있어?
```cypher
MATCH (n:Notice {{notice_id: $notice_id}})-[:ANNOUNCED_BY]->(o:Organization)<-[:ANNOUNCED_BY]-(m:Notice)
WHERE m.notice_id <> n.notice_id
RETURN m.notice_id AS notice_id, m.title AS title, m.deadline AS deadline, o.name AS org
ORDER BY m.deadline LIMIT 50
```
질문: 이 공고에서 말하는 조건 용어들 법령 정의가 뭐야?
```cypher
MATCH (n:Notice {{notice_id: $notice_id}})-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept)
      -[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)
OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle)-[:PART_OF]->(l:ExternalLaw)
OPTIONAL MATCH (d)-[:CITES_LAW]->(x:LawAppendix)-[:PART_OF]->(lx:ExternalLaw)
RETURN DISTINCT k.name AS concept, d.term AS term, l.name AS law, a.article_no AS article_no, x.title AS appendix
LIMIT 20
```
질문: 경남 지역 공고 중에 예비창업자 대상인 거
```cypher
MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(r:Region {{name: '경상남도'}})
MATCH (n)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept {{name: '예비창업자'}})
RETURN DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
ORDER BY n.deadline LIMIT 50
```
질문: 청년이 대상인 수출 분야 공고 있어?
```cypher
MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept {{name: '청년'}})
MATCH (n)-[:IN_SUPPORT_CATEGORY]->(s:SupportCategory {{name: '수출'}})
RETURN DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
ORDER BY n.deadline LIMIT 50
```
질문: 중소기업기본법을 근거로 하는 공고 알려줘
```cypher
MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(:Concept)
      -[:IS_A*0..2]->(:Concept)-[:DEFINED_BY]->(:Definition)-[:CITES_LAW]->(x)-[:PART_OF]->(l:ExternalLaw {{name: '중소기업기본법'}})
RETURN DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
ORDER BY n.deadline LIMIT 50
```
질문: 전라남도 안의 시군이 지역 조건인 모집 공고
```cypher
MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(r:Region)-[:WITHIN*1..2]->(:Region {{name: '전라남도'}})
RETURN DISTINCT n.notice_id AS notice_id, n.title AS title, r.full_name AS region, n.deadline AS deadline
ORDER BY n.deadline LIMIT 50
```
질문: 환경부가 공고한 것 중에 포항 업체가 대상인 거
```cypher
MATCH (n:Notice)-[:ANNOUNCED_BY]->(o:Organization {{name: '기후에너지환경부'}})
MATCH (n)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(r:Region {{name: '포항시'}})
RETURN DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
ORDER BY n.deadline LIMIT 50
```
질문: 전북 중소기업 대상 공고, 도 전체로 나온 것과 시군으로 나온 것 모두
```cypher
MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(r:Region)-[:WITHIN*0..2]->(:Region {{name: '전북특별자치도'}})
MATCH (n)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept {{name: '중소기업'}})
RETURN DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
ORDER BY n.deadline LIMIT 50
```
질문: 충청권에는 어떤 시도가 들어가?
```cypher
MATCH (r:Region)-[:MEMBER_OF]->(:Region {{name: '충청권'}})
RETURN DISTINCT r.name AS region
LIMIT 20
```
질문: 협동조합 기본법이 정의하는 기업 종류는?
```cypher
MATCH (k:Concept)-[:DEFINED_BY]->(:Definition)-[:CITES_LAW]->(x)-[:PART_OF]->(:ExternalLaw {{name: '협동조합 기본법'}})
RETURN DISTINCT k.name AS concept
LIMIT 20
```
질문: 조회수 많은 공고 순서대로 보여줘(조회수는 스키마에 없다)
NONE
질문: 소상공인 기준은 어느 법에 있어?
```cypher
MATCH (:Concept {{name: '소상공인'}})-[:IS_A*0..2]->(:Concept)-[:DEFINED_BY]->(d:Definition)-[:CITES_LAW]->(x)-[:PART_OF]->(l:ExternalLaw)
RETURN DISTINCT d.term AS term, l.name AS law
LIMIT 20
```
질문: 인천 서구는 개편되면 어디가 돼?(개편 전후 관계는 스키마에 없다)
NONE"""

# ---------- ② 코드 검사 ----------
# 데이터·스키마·권한을 바꾸거나 프로시저를 부르는 절. \b로 단어 단위만 잡는다(n.created_at·is_open은 통과)
FORBIDDEN = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD|FOREACH|CALL|USE|INSERT|ALTER|RENAME|GRANT|REVOKE|DENY"
    r"|START|STOP|TERMINATE|SHOW|ENABLE|UNION)\b", re.IGNORECASE)
PROCEDURE_NS = re.compile(r"\b(apoc|gds|dbms|db)\s*\.", re.IGNORECASE)   # 함수로도 쿼리를 실행할 수 있는 이름공간
STRING_LIT = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
STARTS = re.compile(r"^\s*(OPTIONAL\s+)?MATCH\b", re.IGNORECASE)
RETURNS = re.compile(r"\bRETURN\b", re.IGNORECASE)
LIMITS = re.compile(r"\bLIMIT\s+([^\s)]+)", re.IGNORECASE)
REL_BRACKET = re.compile(r"\[[^\[\]]*\]")
VARLEN = re.compile(r"\*\s*(\d+)?\s*(\.\.\s*(\d+)?)?")
QPP = re.compile(r"\{\s*\d*\s*,\s*\d*\s*\}|[\]>\-)]\s*[+*]\s*\(")      # 수량 경로 패턴 {1,} · ->+( 같은 반복
PARAM = re.compile(r"\$(\w+)")
CODE_BLOCK = re.compile(r"```(?:cypher)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
# 관계 패턴 하나: )-[..]-( · )-[..]->( · )<-[..]-( · )--( · )-->( · )<--(
REL_PATTERN = re.compile(r"\)\s*<?-\s*(?:\[[^\[\]]*\]\s*)?-\s*>?\s*(?=\()")
RANGE_START = re.compile(r"\brange\s*\(", re.IGNORECASE)
RANGE_CALL = re.compile(r"\brange\s*\(([^()]*)\)", re.IGNORECASE)
CLAUSE = re.compile(r"\b(?:OPTIONAL\s+MATCH|MATCH|WHERE|WITH|RETURN|UNWIND|ORDER\s+BY|LIMIT|SKIP)\b", re.IGNORECASE)
NODE_VAR = re.compile(r"\(\s*([A-Za-z_]\w*)\s*(?=[:{)])")
REL_VAR = re.compile(r"\[\s*([A-Za-z_]\w*)\s*(?=[:*\]{])")
PATH_VAR = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*(?=(?:shortestPath|allShortestPaths)?\s*\()", re.IGNORECASE)
WORD = re.compile(r"\b[A-Za-z_]\w*\b")
ALIAS = re.compile(r"\bAS\s+([A-Za-z_]\w*)", re.IGNORECASE)

# 공개 검색 계약의 최소 스키마. 기준은 저장소 실적재 스키마 정의서 §3–4,
# Text-to-Cypher 공개 스키마, /api/graph/path의 사용자 반환 필드다.
# 검수/적재 내부 속성, 승인되지 않은 스키마 항목은 포함하지 않는다.
PUBLIC_NODE_PROPERTIES = {
    "Notice": {"notice_id", "title", "source_system", "detail_url", "fetched_at", "deadline", "is_open", "apply_status_kind", "text_requirements"},
    "Requirement": {"req_id", "kind", "logic"},
    "Condition": {"cond_id", "attribute", "operator", "value", "strength", "reviewed"},
    "Concept": {"concept_id", "name", "scheme", "full_name", "level"},
    "Region": {"concept_id", "name", "full_name", "level"},
    "Definition": {"def_id", "term", "needs_review"},
    "LawArticle": {"article_id", "article_no", "article_title"},
    "LawAppendix": {"appendix_id", "title", "table_no", "table_kind"},
    "ExternalLaw": {"law_id", "name", "source_url"},
    "Organization": {"org_id", "name"},
    "SupportCategory": {"category_id", "name"},
}
PUBLIC_OUTPUT_FIELDS = set().union(*PUBLIC_NODE_PROPERTIES.values())
PUBLIC_RELATIONSHIPS = {
    "HAS_REQUIREMENT", "HAS_CONDITION", "ABOUT", "ANNOUNCED_BY", "EXECUTED_BY",
    "IN_SUPPORT_CATEGORY", "WITHIN", "MEMBER_OF", "IS_A", "DEFINED_BY",
    "CITES_LAW", "PART_OF",
}
_REL_ENDPOINTS = {
    "HAS_REQUIREMENT": ({"Notice"}, {"Requirement"}),
    "HAS_CONDITION": ({"Requirement"}, {"Condition"}),
    "ABOUT": ({"Condition"}, {"Concept", "Region"}),
    "ANNOUNCED_BY": ({"Notice"}, {"Organization"}),
    "EXECUTED_BY": ({"Notice"}, {"Organization"}),
    "IN_SUPPORT_CATEGORY": ({"Notice"}, {"SupportCategory"}),
    "WITHIN": ({"Region"}, {"Region"}),
    "MEMBER_OF": ({"Region"}, {"Region"}),
    "IS_A": ({"Concept"}, {"Concept"}),
    "DEFINED_BY": ({"Concept"}, {"Definition"}),
    "CITES_LAW": ({"Definition"}, {"LawArticle", "LawAppendix"}),
    "PART_OF": ({"LawArticle", "LawAppendix"}, {"ExternalLaw"}),
}
_NODE_AUTH = re.compile(
    r"\(\s*(?P<var>[A-Za-z_]\w*)?\s*(?P<labels>(?::\s*[A-Za-z_]\w*)"
    r"(?:\s*\|\s*:?\s*[A-Za-z_]\w*)*)?\s*(?:\{(?P<props>[^{}]*)\})?\s*\)"
)
_NODE_SPAN = re.compile(r"\(\s*(?:[A-Za-z_]\w*)?\s*(?::|\{|\))")
_REL_AUTH = re.compile(
    r"\s*(?P<left><)?-\s*\[(?P<body>[^\[\]]*)\]\s*-"
    r"(?P<right>>)?\s*"
)
_REL_BODY = re.compile(
    r"\s*(?P<var>[A-Za-z_]\w*)?\s*:\s*(?P<types>[A-Za-z_]\w*(?:\s*\|\s*:?\s*[A-Za-z_]\w*)*)"
    r"(?:\s*\*\s*(?:\d+)?\s*(?:\.\.\s*\d*)?)?\s*"
)
_PROPERTY_REF = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)")
_LABEL_PREDICATE = re.compile(r"\b([A-Za-z_]\w*)\s*:\s*([A-Za-z_]\w*)")
# '{is_open: true}'의 true는 라벨이 아니라 값이다. 이것을 라벨로 읽어 정상 조회를 막던 것(2026-12-29)
_BOOL_PROPERTY = re.compile(r"([{,]\s*[A-Za-z_]\w*\s*:)\s*(?:true|false)\b(?=\s*[,}])", re.IGNORECASE)
_GRAPH_INTROSPECTION = re.compile(
    r"\b(keys|properties|labels|type|startNode|endNode|elementId|id|nodes|relationships|"
    r"shortestPath|allShortestPaths)\s*\(", re.IGNORECASE
)
_PROJECTION = re.compile(
    r"\s*(?:DISTINCT\s+)?(?P<var>[A-Za-z_]\w*)\.(?P<prop>[A-Za-z_]\w*)"
    r"(?:\s+AS\s+(?P<alias>[A-Za-z_]\w*))?\s*", re.IGNORECASE
)
_COUNT_PROJECTION = re.compile(
    r"\s*(?:DISTINCT\s+)?count\(\s*(?:DISTINCT\s+)?(?:\*|"
    r"(?P<var>[A-Za-z_]\w*)(?:\.[A-Za-z_]\w*)?)\s*\)"
    r"(?:\s+AS\s+(?P<alias>[A-Za-z_]\w*))?\s*", re.IGNORECASE
)


# 글자·숫자 값만 늘어놓은 목록(IN ['가', '나']). 문자열은 이미 빈칸으로 가려져 있다. 변수나 식이 하나라도 있으면 맞지 않는다
_IN_LITERALS = re.compile(r"\bIN\s*\[[\s,\d]*\]", re.IGNORECASE)


def authorize_public_cypher(query: str) -> tuple[bool, str, frozenset[str]]:
    """Fail-closed allowlist for public graph reads; returns the exact output keys."""
    masked = STRING_LIT.sub(lambda m: " " * len(m.group()), query or "")
    if re.search(r"\b[A-Za-z_]\w*\s*\[[^\]]*\]", _IN_LITERALS.sub(" ", masked)):
        return False, "PUBLIC_DYNAMIC_PROPERTY_DENIED", frozenset()
    if re.search(r"\b[A-Za-z_]\w*\s*\{\s*\.", masked):
        return False, "PUBLIC_MAP_PROJECTION_DENIED", frozenset()
    if _GRAPH_INTROSPECTION.search(masked):
        return False, "PUBLIC_GRAPH_INTROSPECTION_DENIED", frozenset()
    labels_by_var: dict[str, set[str]] = {}
    rel_vars: set[str] = set()
    nodes: list[tuple[re.Match[str], set[str]]] = []

    for match in _NODE_AUTH.finditer(masked):
        labels = {
            value for value in re.findall(r"[A-Za-z_]\w*", match.group("labels") or "")
            if value not in {"AS"}
        }
        if labels - PUBLIC_NODE_PROPERTIES.keys():
            return False, "PUBLIC_NODE_LABEL_REQUIRED", frozenset()
        var = match.group("var")
        if var and labels:
            prior = labels_by_var.get(var)
            if prior is not None and prior != labels:
                return False, "PUBLIC_VARIABLE_REBOUND", frozenset()
            labels_by_var[var] = labels
        props = match.group("props") or ""
        if props:
            keys = re.findall(r"(?:^|,)\s*([A-Za-z_]\w*)\s*:", props)
            if not keys or any(not all(k in PUBLIC_NODE_PROPERTIES[label] for label in labels) for k in keys):
                return False, "PUBLIC_NODE_PROPERTY_DENIED", frozenset()
        nodes.append((match, labels))

    # Every syntactic node pattern in MATCH must have been parsed above. Unknown forms fail closed.
    clauses = list(CLAUSE.finditer(masked))
    for index, clause in enumerate(clauses):
        if not clause.group().upper().endswith("MATCH"):
            continue
        end = clauses[index + 1].start() if index + 1 < len(clauses) else len(masked)
        body = masked[clause.end():end]
        for candidate in _NODE_SPAN.finditer(body):
            absolute = clause.end() + candidate.start()
            if not any(m.start() == absolute for m, _ in nodes):
                return False, "PUBLIC_PATTERN_UNRESOLVED", frozenset()

    # Infer an unlabeled endpoint only when its approved relationship fixes its label.
    node_matches = [m for m, _ in nodes]
    inferred = [
        set(labels) or set(labels_by_var.get(match.group("var") or "", set()))
        for match, labels in nodes
    ]
    for pair_index, (left, right) in enumerate(pairwise(node_matches)):
        edge = _REL_AUTH.search(masked[left.end():right.start()])
        if edge is None:
            continue
        body = edge.group("body")
        parsed = _REL_BODY.fullmatch(body)
        if parsed is None:
            return False, "PUBLIC_RELATIONSHIP_UNRESOLVED", frozenset()
        types = set(re.findall(r"[A-Za-z_]\w*", parsed.group("types")))
        if not types or types - PUBLIC_RELATIONSHIPS:
            return False, "PUBLIC_RELATIONSHIP_DENIED", frozenset()
        endpoints = [_REL_ENDPOINTS[t] for t in types]
        source_domain = set().union(*(pair[0] for pair in endpoints))
        target_domain = set().union(*(pair[1] for pair in endpoints))
        if edge.group("left"):
            source_index, target_index = 1, 0
        elif edge.group("right"):
            source_index, target_index = 0, 1
        else:
            return False, "PUBLIC_RELATIONSHIP_DIRECTION_REQUIRED", frozenset()
        for index, domain in (
            (pair_index + source_index, source_domain),
            (pair_index + target_index, target_domain),
        ):
            if inferred[index]:
                if not inferred[index] <= domain:
                    return False, "PUBLIC_RELATIONSHIP_LABEL_MISMATCH", frozenset()
            else:
                inferred[index] = set(domain)
        if parsed.group("var"):
            rel_vars.add(parsed.group("var"))

    for (match, _), labels in zip(nodes, inferred):
        if not labels:
            return False, "PUBLIC_NODE_LABEL_REQUIRED", frozenset()
        var = match.group("var")
        if var:
            existing = labels_by_var.get(var)
            if existing is not None and existing != labels:
                return False, "PUBLIC_VARIABLE_REBOUND", frozenset()
            labels_by_var[var] = labels

    # WITH may carry an approved node under an alias. Any scalar aliases stay non-node values.
    for with_match in re.finditer(r"\bWITH\b([^\n]*?)(?=\b(?:MATCH|OPTIONAL\s+MATCH|WHERE|RETURN|ORDER\s+BY|LIMIT|SKIP)\b|$)", masked, re.IGNORECASE):
        for item in _split_top(with_match.group(1)):
            projection = re.fullmatch(r"\s*(?:DISTINCT\s+)?([A-Za-z_]\w*)(?:\s+AS\s+([A-Za-z_]\w*))?\s*", item, re.IGNORECASE)
            if projection and projection.group(1) in labels_by_var:
                labels_by_var[projection.group(2) or projection.group(1)] = labels_by_var[projection.group(1)]

    for var, prop in _PROPERTY_REF.findall(masked):
        if var in rel_vars or var not in labels_by_var:
            return False, "PUBLIC_PROPERTY_TARGET_UNRESOLVED", frozenset()
        if not all(prop in PUBLIC_NODE_PROPERTIES[label] for label in labels_by_var[var]):
            return False, "PUBLIC_NODE_PROPERTY_DENIED", frozenset()

    for var, label in _LABEL_PREDICATE.findall(_BOOL_PROPERTY.sub(r"\1", masked)):
        if label not in PUBLIC_NODE_PROPERTIES or var not in labels_by_var or label not in labels_by_var[var]:
            return False, "PUBLIC_LABEL_TARGET_UNRESOLVED", frozenset()

    # Only scalar property projections and counts leave the database boundary.
    returns = list(re.finditer(r"\bRETURN\b", masked, re.IGNORECASE))
    if not returns:
        return False, "PUBLIC_RETURN_REQUIRED", frozenset()
    ret = returns[-1]
    end = next((m.start() for m in clauses if m.start() > ret.end() and m.group().upper() in {"ORDER BY", "LIMIT", "SKIP"}), len(masked))
    projections = _split_top(masked[ret.end():end])
    output_keys: set[str] = set()
    for expr in projections:
        match = _PROJECTION.fullmatch(expr)
        count = _COUNT_PROJECTION.fullmatch(expr)
        if match:
            if match.group("var") not in labels_by_var:
                return False, "PUBLIC_RETURN_TARGET_UNRESOLVED", frozenset()
            output_keys.add(match.group("alias") or f"{match.group('var')}.{match.group('prop')}")
        elif count:
            if count.group("var") and count.group("var") not in labels_by_var:
                return False, "PUBLIC_RETURN_TARGET_UNRESOLVED", frozenset()
            output_keys.add(count.group("alias") or "count(*)")
        else:
            return False, "PUBLIC_RETURN_EXPRESSION_DENIED", frozenset()
    if not output_keys:
        return False, "PUBLIC_RETURN_EMPTY", frozenset()
    return True, "ok", frozenset(output_keys)


def _split_top(text: str) -> list[str]:
    """괄호 밖 쉼표로 나눈다(패턴 목록 MATCH (a), (b)를 하나씩)."""
    out, depth, cur = [], 0, []
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur)); cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [x for x in out if x.strip()]


def _disconnected(sk: str) -> bool:
    """MATCH 패턴이 앞에서 묶인 변수를 하나도 공유하지 않으면(카테시안 곱) True.
    첫 패턴만 예외. WITH·UNWIND의 AS 별칭도 묶인 변수로 본다."""
    marks = list(CLAUSE.finditer(sk))
    bound: set[str] = set()
    first = True
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(sk)
        body = sk[m.end():end]
        kw = m.group(0).upper()
        if not kw.endswith("MATCH"):
            bound |= set(ALIAS.findall(body))
            continue
        for part in _split_top(body):
            names = set(NODE_VAR.findall(part)) | set(REL_VAR.findall(part)) | set(PATH_VAR.findall(part))
            used = set(WORD.findall(part))   # 속성 맵 안에서 앞 변수를 쓰는 경우({notice_id: nid})
            if not first and not ((names | used) & bound):
                return True
            bound |= names
            first = False
    return False


def _optional_where_noop(sk: str) -> bool:
    """OPTIONAL MATCH 뒤 WHERE가 결과를 거르지 못하는 꼴이면 True(2026-12-14 운영: 법령 조건이 안 걸려 무관한 공고 50건).
    - WHERE가 앞선 다른 OPTIONAL MATCH의 변수를 거른다(그 WHERE는 자기 OPTIONAL MATCH만 거른다)
    - 이 OPTIONAL MATCH가 새로 묶은 변수를 뒤에서 하나도 안 쓴다(거르기만 하려던 것이라 행이 그대로 남는다)"""
    marks = list(CLAUSE.finditer(sk))
    bound: set[str] = set()
    optional_vars: set[str] = set()
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(sk)
        body = sk[m.end():end]
        kw = re.sub(r"\s+", " ", m.group(0).upper())
        if not kw.endswith("MATCH"):
            bound |= set(ALIAS.findall(body))
            continue
        names = set(NODE_VAR.findall(body)) | set(REL_VAR.findall(body)) | set(PATH_VAR.findall(body))
        new = names - bound
        bound |= names
        if kw != "OPTIONAL MATCH":
            continue
        if i + 1 < len(marks) and marks[i + 1].group(0).upper() == "WHERE":
            w_end = marks[i + 2].start() if i + 2 < len(marks) else len(sk)
            used_in_where = set(WORD.findall(sk[marks[i + 1].end():w_end]))
            if used_in_where & (optional_vars - new):
                return True
            if new and not (set(WORD.findall(sk[w_end:])) & new):
                return True
        optional_vars |= new
    return False


def _too_many_rels(sk: str) -> bool:
    """패턴 하나에 관계가 MAX_RELS개를 넘거나, 쿼리 전체가 MAX_RELS_TOTAL개를 넘으면 True.
    공고 → 개념 → 정의 → 법령(7개)은 통과하고, 10단계 고정 길이 체인은 막는다."""
    if len(REL_PATTERN.findall(sk)) > MAX_RELS_TOTAL:
        return True
    marks = list(CLAUSE.finditer(sk))
    for i, m in enumerate(marks):
        if not m.group(0).upper().endswith("MATCH"):
            continue
        end = marks[i + 1].start() if i + 1 < len(marks) else len(sk)
        if any(len(REL_PATTERN.findall(part)) > MAX_RELS for part in _split_top(sk[m.end():end])):
            return True
    return False


def _range_too_large(sk: str) -> bool:
    """range(a, b[, step])는 정수 상수만, 개수는 MAX_RANGE 이하."""
    for start in RANGE_START.finditer(sk):
        m = RANGE_CALL.match(sk, start.start())
        if m is None:
            return True
        args = [a.strip() for a in m.group(1).split(",")]
        if not (2 <= len(args) <= 3) or not all(re.fullmatch(r"-?\d+", a) for a in args):
            return True
        a, b = int(args[0]), int(args[1])
        step = int(args[2]) if len(args) == 3 else 1
        if step == 0 or abs(b - a) // abs(step) + 1 > MAX_RANGE:
            return True
    return False


_CATEGORY_NAME = re.compile(r"(SupportCategory\s*\{\s*name\s*:\s*')([^']*)(')")


def fix_category_dots(q: str) -> str:
    """SupportCategory 이름의 가운뎃점을 그래프 표기(ㆍ)로 맞춘다. 모델이 '융자·보증'처럼 다른 점을 써서 0건이 나던 것(v0.9).
    Concept 이름(바이오·헬스 등)은 ·를 쓰므로 SupportCategory {name: '…'} 안만 바꾼다."""
    return _CATEGORY_NAME.sub(lambda m: m.group(1) + re.sub(r"[·‧・•∙]", "ㆍ", m.group(2)) + m.group(3), q)


_CATEGORY_AS_CONDITION = re.compile(r"-\s*\[:HAS_REQUIREMENT\]\s*->\s*\(\s*:Requirement\s*\)\s*-\s*\[:HAS_CONDITION\]\s*->\s*\(\s*:Condition\s*\)"
                                    r"\s*-\s*\[:ABOUT\]\s*->(?=\s*\(\s*(?:[A-Za-z_]\w*)?\s*:\s*SupportCategory\b)")


# 2026-12-29: '함안군 기업만 받는 경영 지원사업'에서 모델이 '경영'과 '기업'을 자격 조건 개념으로 걸어 0건이 됐다.
# 지원 분야 이름과 같은 개념은 그래프에 없고, '기업'은 조건이 아니라 신청자를 두루 부르는 말이다.
_CONDITION_PATH = (r"\s*-\s*\[:HAS_REQUIREMENT\]\s*->\s*\(\s*:Requirement\s*\)\s*-\s*\[:HAS_CONDITION\]\s*->\s*\(\s*:Condition\s*\)"
                   r"\s*-\s*\[:ABOUT\]\s*->\s*")
_CATEGORY_AS_CONCEPT = re.compile(_CONDITION_PATH + r"\(\s*([A-Za-z_]\w*)?\s*:\s*Concept\s*\{\s*name\s*:\s*'(창업|경영|기술|수출|금융|내수|인력)'\s*\}\s*\)")
_ANY_COMPANY = re.compile(r"\bMATCH\s*\(\s*([A-Za-z_]\w*)\s*\)" + _CONDITION_PATH
                          + r"\(\s*([A-Za-z_]\w*)?\s*:\s*Concept\s*\{\s*name\s*:\s*'(?:기업|업체|회사)'\s*\}\s*\)(?=\s*(?:MATCH|WHERE|RETURN)\b)", re.IGNORECASE)


def _drop_any_company(m: re.Match[str]) -> str:
    before, after = m.string[:m.start()], m.string[m.end():]
    # 앞에서 이미 찾은 공고에 덧붙인 조건이고, 그 변수를 다른 곳에서 쓰지 않을 때만 뺀다
    if not re.search(rf"\bMATCH\s*\(\s*{m[1]}\s*:\s*Notice\b", before) or (m[2] and re.search(rf"\b{m[2]}\b", before + after)):
        return m.group(0)
    return f"MATCH ({m[1]})"


def fix_category_path(q: str) -> str:
    """지원 분야는 자격 조건이 아니라 공고에 바로 붙어 있다. 모델이 조건 경로로 쓰면 바른 관계로 고친다(그 경로로는 찾을 것이 없다)."""
    q = _CATEGORY_AS_CONCEPT.sub(lambda m: f"-[:IN_SUPPORT_CATEGORY]->({m[1] or ''}:SupportCategory {{name: '{m[2]}'}})", q)
    return _ANY_COMPANY.sub(_drop_any_company, _CATEGORY_AS_CONDITION.sub("-[:IN_SUPPORT_CATEGORY]->", q))


_REGION_NAME = re.compile(r"(:\s*Region\s*\{[^{}]*?)\bname(\s*:\s*'[^']*\S\s+\S[^']*')")
_ORG_NAME = re.compile(r"(:\s*Organization\s*\{\s*name\s*:\s*')([^'\\]*)(')")
_ORG_VAR = re.compile(r"\(\s*([A-Za-z_]\w*)\s*:\s*Organization\b")
_ORDER_BY = re.compile(r"\bORDER\s+BY\s+(.*?)(?=\bLIMIT\b|\bSKIP\b|$)", re.IGNORECASE | re.DOTALL)


# '창업진흥원에서 지금 신청받는 사업'은 공고를 낸 곳인지 맡은 곳인지 정하지 않은 말이다. 한쪽만 찾으면 답이 비므로 둘 다 찾는다(2026-12-31)
# 2027-01-01: '소진공이 지금 돌리고 있는 사업'에 1건만 나왔다. 기업마당은 부처를 공고 기관으로, 공단을 수행 기관으로 적어 모집 중인 15건 중 14건이 수행 기관 쪽에 있다.
# 그래서 어떻게 묻든 낸 곳이나 맡은 곳을 분명히 말하지 않았으면 둘 다 찾는다.
_ORG_ASKS = re.compile(r"\s*에서는?\s*(?:(?:지금|현재|요즘|아직|당장)\s*)?(?:신청|접수|모집)")
_ORG_ROLE = re.compile(r"낸|내놓은|올린|올라온|명의|공고한|발표한|게시한|맡|수행|운영|주관|집행|전담|담당|취급")
_ORG_AS_CONCEPT = re.compile(_CONDITION_PATH + r"\(\s*([A-Za-z_]\w*)?\s*:\s*Concept\s*(\{\s*name\s*:\s*'([^']+)'\s*\})\s*\)")
_ORG_AS_CONCEPT_WHERE = re.compile(_CONDITION_PATH + r"\(\s*([A-Za-z_]\w*)\s*:\s*Concept\s*\)(\s*WHERE\s*\(?\s*\1\.name\s*=\s*'([^']+)')", re.IGNORECASE)


def fix_org_relation(q: str, question: str) -> str:
    orgs = [question[a:b] for a, b in org_spans(question)]
    if not orgs or _ORG_ROLE.search(question):
        return q
    q = _ORG_AS_CONCEPT.sub(lambda m: f"-[:ANNOUNCED_BY|EXECUTED_BY]->({m[1] or ''}:Organization {m[2]})" if any(o in m[3] or m[3] in o for o in orgs) else m[0], q)
    q = _ORG_AS_CONCEPT_WHERE.sub(lambda m: f"-[:ANNOUNCED_BY|EXECUTED_BY]->({m[1]}:Organization){m[2]}" if any(o in m[3] or m[3] in o for o in orgs) else m[0], q)
    return re.sub(r"\[:(?:ANNOUNCED_BY|EXECUTED_BY)\](?=\s*->\s*\(\s*\w*\s*:\s*Organization\b)", "[:ANNOUNCED_BY|EXECUTED_BY]", q)


# 기관이 내거나 맡은 공고를 물었는데 조회문에 기관 이름이 없으면 상관없는 공고가 한도까지 나온다. '산업통상부 국가기술표준원에서 지금 접수 중인'에 50건을 보여 줬다(2026-12-31)
_ORG_DOES = re.compile(r"\s*(?:이|가|에서|에서는|은|는|측에서|쪽에서)\s*(?:\S+\s+){0,2}?(?:낸|내는|내놓은|올린|공고한|공고하는|발표한|게시한|맡|수행|운영|주관|집행|돌리|굴리|진행|하는|하고)")


_ANNOUNCED_ORG = re.compile(r"\[:ANNOUNCED_BY\](?=\s*->\s*\(\s*\w*\s*:\s*Organization\s*\{)")


def executed_instead(q: str, question: str) -> str | None:
    """'소진공이 낸 공고'가 0건일 때 한 번 더 볼 조회문(같은 기관이 맡아 하는 공고). 직접 낸 것만 묻거나 맡은 곳도 함께 물으면 None."""
    if len(_ANNOUNCED_ORG.findall(q)) != 1 or "EXECUTED_BY" in q or "직접" in question or not org_spans(question):
        return None
    return _ANNOUNCED_ORG.sub("[:EXECUTED_BY]", q)


def misses_org(q: str, question: str) -> bool:
    """질문은 기관으로 공고를 찾는데 조회문이 기관 이름을 조건으로 걸지 않았는가."""
    spans = org_spans(question)
    asked = [question[a:b] for a, b in spans if _ORG_ASKS.match(question[b:]) or _ORG_DOES.match(question[b:])]
    # '산업통상부 국가기술표준원에서'처럼 아는 이름 뒤에 한 낱말이 더 붙기도 한다
    tails = [re.sub(r"^\s[가-힣A-Za-z0-9·]+?(?=에서|이\s|가\s)", "", question[b:]) for _, b in spans]
    if not asked and not any(_ORG_ASKS.match(t) or _ORG_DOES.match(t) for t in tails):
        return False
    if inline := re.findall(r":\s*Organization\s*\{[^}]*\bname\s*:\s*'([^']*)'", q):
        # 질문에 있는 다른 이름(윗기관)만 걸고 정작 물은 기관은 빠진 조회문. 줄임말을 푼 이름은 질문에 없으므로 걸리지 않는다
        return bool(asked) and all(n in question and not any(n in a or a in n for a in asked) for n in inline)
    names = re.findall(r"([A-Za-z_]\w*)\s*:\s*Organization\b", q)
    return not any(re.search(rf"\b{v}\.name\b\s*\)?\s*(?:=|IN\b|CONTAINS\b|STARTS\b|ENDS\b)", q, re.IGNORECASE) for v in names)


_JEONNAM = "전남광주통합특별시"  # 2026-07 통합
_SIDO_OF = {**{k: v or _JEONNAM for k, v in SIDO.items()}, **{v: v for v in SIDO.values() if v}, "전라남도": _JEONNAM, "광주광역시": _JEONNAM, _JEONNAM: _JEONNAM}
_SIDO_CITY = re.compile(rf"(?<![가-힣])({'|'.join(sorted(_SIDO_OF, key=len, reverse=True))})\s+([가-힣]{{1,3}}[시군구])(?=[\s에의이랑와과,]|$)(?!\s+[가-힣]{{1,3}}구(?:\s|에|의|$))")
_REGION_CONDITION = re.compile(rf"({_CONDITION_PATH}\(\s*(?:[A-Za-z_]\w*)?\s*:\s*)(?:Region|Concept)(\s*\{{\s*)(?:full_)?name(\s*:\s*)'([^']+)'")


def fix_city_condition(q: str, question: str) -> str:
    """'경기도 화성시 기업만'에서 모델이 경기도와 화성시를 조건 두 개로 걸거나 화성시를 빼면 찾는 것이 없거나 달라진다. 질문대로 시군구 하나로 모은다(2026-12-29).
    질문에 지역이 하나일 때만 고친다."""
    pairs = _SIDO_CITY.findall(question)
    if len(pairs) != 1:
        return q
    sido, city = _SIDO_OF[pairs[0][0]], pairs[0][1]
    names = sorted((k for k, v in _SIDO_OF.items() if v == sido), key=len, reverse=True)
    if len(re.findall("|".join(names), question)) != 1:
        return q
    return _REGION_CONDITION.sub(lambda m: f"{m[1]}Region{m[2]}full_name{m[3]}'{sido} {city}'" if m[4].split()[-1] in (*names, city) else m[0], q)


def fix_region_names(q: str) -> str:
    """'서울특별시 중구'처럼 상위 지역까지 붙은 이름은 name이 아니라 full_name에 있다."""
    q = _REGION_NAME.sub(r"\1full_name\2", q)
    for var in set(re.findall(r"\(\s*([A-Za-z_]\w*)\s*:\s*Region\b", q)):
        q = re.sub(rf"\b{var}\.name(\s*=\s*'[^']*\S\s+\S[^']*')", rf"{var}.full_name\1", q)
    if "HAS_CONDITION" in q:  # 2026-07 통합 뒤 공고 조건은 새 이름에만 걸려 있다. 같은 시군구라 뜻이 바뀌지 않는다(시도 전체는 바꾸지 않는다)
        q = re.sub(r"(full_name\s*[:=]\s*')(?:광주광역시|전라남도)(\s+\S)", r"\1전남광주통합특별시\2", q)
    return q


def fix_org_names(q: str, resolve) -> str:
    """기관 이름 값을 그래프 표기로 맞춘다. CONTAINS로 찾은 줄임말도 정식 이름으로 바꾼다(코트라 → 대한무역투자진흥공사)."""
    def name(value: str) -> str:
        new = resolve(value)
        return value if "'" in new or "\\" in new else new

    q = _ORG_NAME.sub(lambda m: m[1] + name(m[2]) + m[3], q)
    for var in set(_ORG_VAR.findall(q)):
        q = re.sub(rf"(\b{var}\.name\s*(?:=|CONTAINS|STARTS\s+WITH)\s*')([^'\\]*)(')", lambda m: m[1] + name(m[2]) + m[3], q, flags=re.IGNORECASE)
    return q


def count_distinct_notices(q: str) -> str:
    """공고 하나가 조건 여러 개로 걸리면 count(n)이 같은 공고를 여러 번 센다. 공고 수는 서로 다른 공고로 센다."""
    for var in set(re.findall(r"\(\s*([A-Za-z_]\w*)\s*:\s*Notice\b", q)):
        q = re.sub(rf"\bcount\s*\(\s*{var}(\.notice_id)?\s*\)", rf"count(DISTINCT {var}\1)", q, flags=re.IGNORECASE)
    return q


def drop_invalid_order(q: str) -> str:
    """RETURN DISTINCT가 돌려주지 않는 값으로 정렬하면 Neo4j가 실행을 거부한다. 그 정렬만 뺀다."""
    masked = STRING_LIT.sub(lambda m: " " * len(m.group()), q)
    rets = list(RETURNS.finditer(masked))
    if not rets or not re.match(r"\s*DISTINCT\b", masked[rets[-1].end():], re.IGNORECASE):
        return q
    order = _ORDER_BY.search(masked, rets[-1].end())
    if order is None:
        return q
    head = masked[rets[-1].end():order.start()]
    keys = {re.sub(r"\s+(ASC|DESC)\s*$", "", x.strip(), flags=re.IGNORECASE) for x in _split_top(order.group(1))}
    shown = {x.strip() for x in re.split(r"\bAS\b|,|\bDISTINCT\b", head, flags=re.IGNORECASE)}
    return q if keys <= shown else q[:order.start()] + q[order.end():]


def extract_cypher(text: str) -> str:
    """모델 출력에서 쿼리만 꺼낸다. 코드 블록이 있으면 그 안, 없으면 전체."""
    m = CODE_BLOCK.search(text or "")
    return (m.group(1) if m else (text or "")).strip()


def _skeleton(q: str) -> str | None:
    """문자열 값을 비운 쿼리. 값 안의 단어('CREATE' 같은 이름)를 절로 오인하지 않고, 값 밖의 주석·세미콜론만 본다.
    닫히지 않은 따옴표가 남으면 None."""
    sk = STRING_LIT.sub("''", q)
    return None if ("'" in sk.replace("''", "") or '"' in sk) else sk


def today_kst() -> str:
    """Text2Cypher의 $today(한국 날짜). 그래프의 is_open은 적재 때 값이라 마감일로 한 번 더 거른다(2026-12-03)."""
    from tools.graphrag.clock import today_kst as current_date

    return current_date().isoformat()


def validate_cypher(query: str, params: frozenset[str] | set[str] = frozenset()) -> tuple[bool, str, str]:
    """(통과 여부, 사유, 실행할 쿼리). 통과하지 못하면 실행하지 않는다. LIMIT이 없으면 붙여서 돌려준다.
    params: 실행 때 넘길 파라미터 이름(그 밖의 $이름은 거부)."""
    q = (query or "").strip().rstrip(";").strip()
    if not q or q.upper() == "NONE":
        return False, "EMPTY_OR_NONE", ""
    if len(q) > MAX_CHARS:
        return False, "TOO_LONG", ""
    sk = _skeleton(q)
    if sk is None:
        return False, "UNCLOSED_QUOTE", ""
    if "//" in sk or "/*" in sk:
        return False, "COMMENT", ""
    if ";" in sk:
        return False, "MULTI_STATEMENT", ""
    if "`" in sk:
        return False, "BACKTICK", ""
    if (m := FORBIDDEN.search(sk)):
        return False, f"FORBIDDEN:{m.group(1).upper()}", ""
    if (m := PROCEDURE_NS.search(sk)):
        return False, f"FORBIDDEN_NS:{m.group(1).lower()}", ""
    if not STARTS.search(sk):
        return False, "NOT_MATCH", ""
    if not RETURNS.search(sk):
        return False, "NO_RETURN", ""
    for br in REL_BRACKET.finditer(sk):
        inner = br.group(0)
        if "*" not in inner:
            continue
        v = VARLEN.search(inner)
        lo, rng, hi = v.group(1), v.group(2), v.group(3)
        upper = (int(hi) if hi else None) if rng else (int(lo) if lo else None)
        if upper is None or upper > MAX_HOPS:
            return False, "PATH_TOO_LONG", ""
    if QPP.search(sk):
        return False, "QUANTIFIED_PATH", ""
    if _too_many_rels(sk):
        return False, "TOO_MANY_RELS", ""
    if _range_too_large(sk):
        return False, "RANGE_TOO_LARGE", ""
    if _disconnected(sk):
        return False, "DISCONNECTED_PATTERN", ""
    if _optional_where_noop(sk):
        return False, "OPTIONAL_WHERE_NOOP", ""
    unknown = set(PARAM.findall(sk)) - set(params)
    if unknown:
        return False, f"UNKNOWN_PARAM:{','.join(sorted(unknown))}", ""
    limits = LIMITS.findall(sk)
    for v in limits:
        if not v.isdigit() or int(v) > MAX_ROWS:
            return False, "LIMIT_TOO_LARGE", ""
    # WITH의 LIMIT은 최종 RETURN의 반환 행 상한을 보장하지 않는다.
    # 문자열은 이미 마스킹됐으며 괄호 내부의 절은 제외한다.
    depth = 0
    top_level = []
    for ch in sk:
        if ch in "([{":
            depth += 1
            top_level.append(" ")
        elif ch in ")]}":
            depth -= 1
            top_level.append(" ")
        else:
            top_level.append(ch if depth == 0 else " ")
    top = "".join(top_level)
    returns = list(RETURNS.finditer(top))
    if not returns:
        return False, "NO_RETURN", ""
    if not LIMITS.search(top, returns[-1].end()):
        return True, "ok", f"{q}\nLIMIT {MAX_ROWS}"
    return True, "ok", q


# 모델이 공고 제목만 돌려주면 화면에 마감일·D-day가 비었다(2026-12-14 운영 점검).
# 공고 id가 있고 마감일이 없는 행에 고정 조회로 마감일을 채운다. 실패하면 그대로 둔다.
# 마감일이 없는 공고(예산 소진 시까지·상시 등)는 모집 방식(apply_status_kind)을 대신 채운다.
# 모델이 n.deadline AS deadline을 돌려줘도 값이 null이면 없는 것으로 본다(운영 확인 2026-12-14).
_DEADLINE_Q = ("MATCH (n:Notice) WHERE n.notice_id IN $ids "
               "RETURN n.notice_id AS notice_id, n.deadline AS deadline, n.apply_status_kind AS apply_status_kind")


def fill_deadlines(graph: Any, rows: list[dict]) -> None:
    ids = list(dict.fromkeys(str(r["notice_id"]) for r in rows
                             if isinstance(r, dict) and r.get("notice_id") and not r.get("deadline")))
    if not ids:
        return
    try:
        found = {str(x.get("notice_id")): x for x in graph.read_cypher(_DEADLINE_Q, {"ids": ids})}
    except Exception as e:  # noqa: BLE001 - 마감일은 보조 정보라 조회 실패가 답을 막지 않는다
        log.warning("deadline fill failed: %s", type(e).__name__)
        return
    for r in rows:
        if not (isinstance(r, dict) and r.get("notice_id")) or r.get("deadline"):
            continue
        x = found.get(str(r["notice_id"])) or {}
        if x.get("deadline"):
            r["deadline"] = x["deadline"]
        elif x.get("apply_status_kind") and not r.get("apply_status_kind"):
            r["apply_status_kind"] = x["apply_status_kind"]


# ---------- 생성 → 검사 → 실행 ----------
class CypherState(TypedDict, total=False):
    question: str
    notice_id: str | None
    include_closed: bool
    scoped_open: bool
    raw: str                       # 모델 출력에서 꺼낸 쿼리(검사 전)
    cypher: str | None             # 검사를 통과해 실행한 쿼리
    reject: str | None             # 마지막 거부 사유
    attempts: int
    rows: list[dict]
    outcome: str                   # answered · empty · held · degraded
    reason_code: str | None
    provider: str | None
    executed_instead: bool         # 낸 공고가 없어 맡아 하는 공고를 대신 찾았다
    tools_used: Annotated[list[str], operator.add]


# 모델 서버 한도(입력+출력 4,096토큰)에 답이 들어갈 자리를 남긴다. 화면은 질문을 1,000자까지 받는다
MAX_QUESTION = 300


def _messages(s: CypherState) -> list[dict]:
    ctx = ("[상황] 사용자가 공고 상세를 보고 있음. 그 공고는 $notice_id로 가리킨다." if s.get("notice_id")
           else "[상황] 보고 있는 공고 없음. $notice_id를 쓰지 않는다.")
    user = f"{ctx}\n[상황] 마감 공고 포함 설정: {'켜짐' if s.get('include_closed') else '꺼짐'}.\n질문: {(s.get('question') or '')[:MAX_QUESTION]}"
    if orgs := find_orgs(s.get("question", "")):
        user += "\n[기관 이름] " + ", ".join(f"'{a}' = 기관 '{b}'" for a, b in orgs.items())
    if s.get("reject") == "ORG_CONDITION_MISSING":
        user += "\n\n이전 쿼리에 질문의 기관 이름이 없어 거부됨. 기관은 (:Organization {name: '…'})로 걸고 ANNOUNCED_BY나 EXECUTED_BY로 잇는다."
    elif s.get("reject"):
        user += f"\n\n이전 쿼리가 검사에서 거부됨(사유: {s['reject']}). 규칙에 맞게 다시 쓰거나, 조회로 답할 수 없으면 NONE만 출력한다."
    return [{"role": "system", "content": CYPHER_SYSTEM}, {"role": "user", "content": user}]


def build_text2cypher(router: LLMRouter | None, graph: Any):
    """router: 모델 라우터(extract 역할). graph: read_cypher(query, params)를 가진 저장소(Neo4jGraphRepository)."""
    org_names = OrgNames(graph)

    async def normalize(q: str, question: str) -> str:
        """모델이 고른 뜻은 그대로 두고 표기만 그래프에 맞춘다."""
        q = count_distinct_notices(drop_invalid_order(fix_region_names(fix_city_condition(fix_org_relation(fix_category_path(fix_category_dots(q)), question), question))))
        return await asyncio.to_thread(fix_org_names, q, org_names.resolve) if "Organization" in q else q

    async def n_generate(s: CypherState) -> dict:
        n = s.get("attempts", 0) + 1
        if router is None or graph is None:
            return {"attempts": n, "raw": "", "outcome": "degraded", "reason_code": "SERVICE_DEGRADED", "tools_used": ["generate_cypher"]}
        try:
            with llm_call_context(purpose="text2cypher_generate", agent="graph_query",
                                  call_site="text2cypher.n_generate"):
                c = await router.generate("extract", _messages(s))
        except (AllProvidersFailed, LLMError) as e:
            log.warning("text2cypher generate failed: %s", type(e).__name__)
            return {"attempts": n, "raw": "", "outcome": "degraded", "reason_code": "SERVICE_DEGRADED", "tools_used": ["generate_cypher"]}
        return {"attempts": n, "raw": await normalize(extract_cypher(c.text), s.get("question") or ""), "provider": c.provider, "tools_used": ["generate_cypher"]}

    async def n_validate(s: CypherState) -> dict:
        params = ({"notice_id"} if s.get("notice_id") else set()) | {"today"}
        ok, why, q = validate_cypher(s.get("raw", ""), params)
        if ok:
            authorized, why, _ = authorize_public_cypher(q)
            ok = authorized
        if ok:
            try:
                q, scoped = scope_current_notices(q, has_reference=bool(s.get("notice_id")),
                                                  include_closed=bool(s.get("include_closed")))
                ok, why, q = validate_cypher(q, params)
                if ok:
                    ok, why, _ = authorize_public_cypher(q)
            except ValueError as e:
                ok, why, q = False, str(e), ""
            if ok and misses_org(q, s.get("question") or ""):
                ok, why = False, "ORG_CONDITION_MISSING"
            if ok:
                return {"cypher": q, "scoped_open": scoped, "reject": None, "tools_used": ["validate_cypher"]}
        log.warning("text2cypher rejected (%s), attempt %s", why, s.get("attempts"))
        return {"cypher": None, "reject": why, "tools_used": ["validate_cypher"]}

    def after_validate(s: CypherState) -> str:
        if s.get("cypher"):
            return "run_cypher"
        if s.get("reject") == "EMPTY_OR_NONE":  # 모델이 조회로 답할 수 없다고 했다. 다시 묻지 않는다
            return "finalize"
        return "generate_cypher" if s.get("attempts", 0) < MAX_ATTEMPTS else "finalize"

    async def n_run(s: CypherState) -> dict:
        params = {**({"notice_id": s["notice_id"]} if s.get("notice_id") else {}), "today": today_kst()}
        authorized, why, output_keys = authorize_public_cypher(s.get("cypher", ""))
        if not authorized:
            return {"rows": [], "outcome": "held", "reason_code": "CYPHER_BLOCKED",
                    "reject": why, "tools_used": ["validate_cypher"]}
        try:
            rows = await asyncio.to_thread(graph.read_cypher, s["cypher"], params)
            if any(
                not (set(row) <= output_keys or set(row) <= PUBLIC_OUTPUT_FIELDS)
                for row in rows
            ):
                log.warning("text2cypher rejected database result fields")
                return {"rows": [], "outcome": "held", "reason_code": "CYPHER_BLOCKED",
                        "reject": "PUBLIC_RESULT_FIELDS_MISMATCH", "tools_used": ["validate_cypher", "run_cypher"]}
        except Exception as e:  # noqa: BLE001 - 연결 끊김·문법 오류·시간 초과·(②를 통과한) 쓰기 시도 모두 실행 실패로 본다
            log.warning("text2cypher run failed: %s", type(e).__name__)
            return {"rows": [], "outcome": "degraded", "reason_code": "CYPHER_FAILED", "tools_used": ["run_cypher"]}
        extra: dict = {}
        if not rows and (other := executed_instead(s["cypher"], s.get("question") or "")):
            try:
                rows = await asyncio.to_thread(graph.read_cypher, other, params)
            except Exception as e:  # noqa: BLE001 - 덧붙인 조회라 실패하면 원래대로 0건으로 답한다
                log.warning("text2cypher executed-by lookup failed: %s", type(e).__name__)
            if rows:
                extra = {"cypher": other, "executed_instead": True}
        rows = rows[:MAX_ROWS]
        await asyncio.to_thread(fill_deadlines, graph, rows)
        return {**extra, "rows": rows, "outcome": "answered" if rows else "empty", "tools_used": ["run_cypher"]}

    async def n_finalize(s: CypherState) -> dict:
        if s.get("outcome"):
            return {}
        return {"outcome": "held", "reason_code": "CYPHER_BLOCKED" if s.get("reject") != "EMPTY_OR_NONE" else "NO_CYPHER"}

    g = StateGraph(CypherState)
    g.add_node("generate_cypher", n_generate)
    g.add_node("validate_cypher", n_validate)
    g.add_node("run_cypher", n_run)
    g.add_node("finalize", n_finalize)
    g.add_edge(START, "generate_cypher")
    g.add_conditional_edges("generate_cypher", lambda s: "finalize" if s.get("outcome") == "degraded" else "validate_cypher")
    g.add_conditional_edges("validate_cypher", after_validate)
    g.add_edge("run_cypher", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


async def run_text2cypher(app, question: str, notice_id: str | None = None, *, include_closed: bool = False) -> dict:
    """결과: {outcome, reason_code, cypher, rows, attempts, reject, tools_used, prompt_version}."""
    s = await app.ainvoke({"question": question, "notice_id": notice_id, "include_closed": include_closed,
                          "attempts": 0, "tools_used": []},
                          config={"recursion_limit": 12})
    keys = ("outcome", "reason_code", "cypher", "rows", "attempts", "reject", "tools_used", "provider", "executed_instead")
    return {**{k: s.get(k) for k in keys}, "rows": s.get("rows") or [], "prompt_version": PROMPT_VERSION}
