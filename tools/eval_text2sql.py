"""그래프(Text2Cypher)와 관계형 DB(Text2SQL) 비교: 같은 질문·같은 데이터·같은 모델로 모델이 쓴 쿼리를 채점한다.

  uv run python tools/eval_text2sql.py export --out-dir data/eval/text2cypher/v1/sql/20261210
      Aura(읽기 전용)의 공개 스키마 노드·관계를 SQLite로 옮기고, 같은 시점에 정답(gold)을 다시 뽑아 질문 사본에 넣는다.
  $env:MODELS_CONFIG="config/models.eval.yaml"
  uv run python tools/eval_text2sql.py run --out-dir <위 폴더> --arm sql --repeat 3
  uv run python tools/eval_text2sql.py run --out-dir <위 폴더> --arm cypher --repeat 3
  uv run python tools/eval_text2sql.py report --out-dir <위 폴더>

공정성 설정
- 데이터: SQLite는 같은 시점 Aura에서 옮긴 것이다(노드·관계 수를 manifest에 남기고 원본과 같은지 확인한다).
  SQL 표는 그래프를 정규화한 것이다: 노드 라벨마다 표 하나, 관계 종류마다 연결 표 하나. 서비스 쪽 Text2Cypher가 공개하는
  스키마(PUBLIC_NODE_PROPERTIES·PUBLIC_RELATIONSHIPS)만 옮긴다.
- 질문·정답: data/eval/text2cypher/v1/questions.jsonl(사람 검수 60문항). 정답은 기준 Cypher로 같은 시점에 뽑고 두 팔이 같은 정답을 쓴다.
- 모델·흐름: 같은 라우터(extract 역할)·같은 흐름(작성 → 코드 검사 → 거부면 사유를 붙여 1회 재작성 → 읽기 전용 실행 → 최대 50행).
  SQL 프롬프트는 Cypher 프롬프트(text2cypher-v0.6)의 규칙·값 목록·예시를 SQL로 옮긴 것이다.
- 채점: tools/eval_text2cypher.py의 score_answer·summarize를 그대로 쓴다(정답 값과 가장 많이 겹치는 열로 집합 비교).
알려진 차이(결과 해석 때 함께 적는다)
- Cypher 팔은 서비스 경로 그대로 실행 전에 모집 중 공고 범위를 코드로 덧붙인다(scope_current_notices). SQL 팔에는 같은 코드가 없어
  프롬프트 규칙(규칙 7)에만 기댄다.
- Cypher 팔의 공개 스키마 허용 목록 검사(authorize_public_cypher)에 대응하는 SQL 검사는 표 이름 허용 목록과 SQLite 권한 콜백이다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.eval_text2cypher import QUESTIONS, load_jsonl, score_answer, summarize

PROMPT_VERSION_SQL_V01 = "text2sql-v0.1(text2cypher-v0.6 대응)"
PROMPT_VERSION_SQL_V02 = "text2sql-v0.2(text2cypher-v0.9 대응)"
PROMPT_VERSION_SQL = PROMPT_VERSION_SQL_V02  # 기본. 예전 결과 재현은 run --sql-prompt v0.1
MAX_ROWS = 50
MAX_ATTEMPTS = 2
MAX_CHARS = 6000          # SQL은 같은 질의도 길어서 Cypher(3000)의 두 배로 둔다
TIMEOUT_S = 10.0          # Cypher 실행 시간 제한과 같다

# ---------- 그래프 → SQLite ----------
NODES = {  # 라벨: (표, 키, [열])
    "Notice": ("notice", "notice_id", ["title", "source_system", "deadline", "is_open", "apply_status_kind", "detail_url"]),
    "Requirement": ("requirement", "req_id", ["kind", "logic"]),
    "Condition": ("condition", "cond_id", ["attribute", "operator", "value", "strength"]),
    "Concept": ("concept", "concept_id", ["name", "scheme", "full_name", "level"]),
    "Definition": ("definition", "def_id", ["term", "needs_review"]),
    "LawArticle": ("law_article", "article_id", ["article_no", "article_title"]),
    "LawAppendix": ("law_appendix", "appendix_id", ["title"]),
    "ExternalLaw": ("external_law", "law_id", ["name", "source_url"]),
    "Organization": ("organization", "org_id", ["name"]),
    "SupportCategory": ("support_category", "category_id", ["name"]),
}
EDGES = {  # 표: (출발 라벨, 관계, 도착 라벨, 출발 열, 도착 열)
    "notice_requirement": ("Notice", "HAS_REQUIREMENT", "Requirement", "notice_id", "req_id"),
    "requirement_condition": ("Requirement", "HAS_CONDITION", "Condition", "req_id", "cond_id"),
    "condition_concept": ("Condition", "ABOUT", "Concept", "cond_id", "concept_id"),
    "notice_announced_by": ("Notice", "ANNOUNCED_BY", "Organization", "notice_id", "org_id"),
    "notice_executed_by": ("Notice", "EXECUTED_BY", "Organization", "notice_id", "org_id"),
    "notice_support_category": ("Notice", "IN_SUPPORT_CATEGORY", "SupportCategory", "notice_id", "category_id"),
    "region_within": ("Region", "WITHIN", "Region", "region_id", "parent_region_id"),
    "region_member_of": ("Region", "MEMBER_OF", "Region", "region_id", "group_region_id"),
    "concept_is_a": ("Concept", "IS_A", "Concept", "concept_id", "parent_concept_id"),
    "concept_definition": ("Concept", "DEFINED_BY", "Definition", "concept_id", "def_id"),
    "definition_law_article": ("Definition", "CITES_LAW", "LawArticle", "def_id", "article_id"),
    "definition_law_appendix": ("Definition", "CITES_LAW", "LawAppendix", "def_id", "appendix_id"),
    "law_article_law": ("LawArticle", "PART_OF", "ExternalLaw", "article_id", "law_id"),
    "law_appendix_law": ("LawAppendix", "PART_OF", "ExternalLaw", "appendix_id", "law_id"),
}
KEY_OF = {lab: v[1] for lab, v in NODES.items()} | {"Region": "concept_id"}
TABLES = {v[0] for v in NODES.values()} | set(EDGES)


def model_label(env: dict | None = None) -> str:
    """결과 파일에 남길 쿼리 생성 모델 이름. 로컬 모델 설정(models.eval_local.yaml)이면 VLLM_MODEL을 적는다(2026-12-16:
    9B로 잰 결과에 gpt-6-luna라고 찍히던 것을 고침)."""
    env = os.environ if env is None else env
    if env.get("EVAL_LLM_MODEL"):
        return env["EVAL_LLM_MODEL"]
    cfg = env.get("MODELS_CONFIG", "")
    if "eval_local" in cfg:
        return f"{env.get('VLLM_MODEL') or 'VLLM_MODEL 없음'}({cfg}, RunPod vLLM)"
    return "gpt-6-luna(config/models.eval.yaml 기본값)"


def _repo():
    from tools.eval_text2cypher import repo
    return repo()


def _val(v):
    if v is None or isinstance(v, (int, float, str)):
        return int(v) if isinstance(v, bool) else v
    if hasattr(v, "iso_format"):
        return v.iso_format()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return json.dumps(v, ensure_ascii=False, default=str)


def export_sqlite(r, db: Path) -> dict:
    read = lambda q: r.read_cypher(q, {}, timeout_s=120, max_rows=10_000_000)
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    counts: dict[str, dict] = {}
    for lab, (tab, key, cols) in NODES.items():
        extra = ", is_region INTEGER" if lab == "Concept" else ""
        con.execute(f"CREATE TABLE {tab} ({key} TEXT PRIMARY KEY, {', '.join(c + ' TEXT' if c != 'is_open' else c + ' INTEGER' for c in cols)}{extra})")
        proj = ", ".join([f"n.{key} AS {key}"] + [f"n.{c} AS {c}" for c in cols] + (["n:Region AS is_region"] if lab == "Concept" else []))
        rows = read(f"MATCH (n:{lab}) RETURN {proj}")
        if any(x[key] is None for x in rows):
            raise SystemExit(f"{lab}.{key}가 비어 있는 노드가 있습니다")
        names = [key] + cols + (["is_region"] if lab == "Concept" else [])
        con.executemany(f"INSERT INTO {tab} VALUES ({', '.join('?' * len(names))})", [[_val(x[c]) for c in names] for x in rows])
        counts[tab] = {"graph": len(rows)}
    for tab, (a, rel, b, ca, cb) in EDGES.items():
        con.execute(f"CREATE TABLE {tab} ({ca} TEXT NOT NULL, {cb} TEXT NOT NULL)")
        rows = read(f"MATCH (a:{a})-[:{rel}]->(b:{b}) RETURN a.{KEY_OF[a]} AS s, b.{KEY_OF[b]} AS t")
        con.executemany(f"INSERT INTO {tab} VALUES (?, ?)", [(x["s"], x["t"]) for x in rows])
        con.execute(f"CREATE INDEX ix_{tab}_s ON {tab}({ca})")
        con.execute(f"CREATE INDEX ix_{tab}_t ON {tab}({cb})")
        counts[tab] = {"graph": len(rows)}
    for idx in ("concept(name)", "concept(full_name)", "concept(scheme)", "condition(attribute)", "notice(is_open)", "notice(deadline)",
                "organization(name)", "support_category(name)"):
        con.execute(f"CREATE INDEX ix_{re.sub(r'[^a-z]+', '_', idx)} ON {idx}")
    con.commit()
    for tab, c in counts.items():
        c["sqlite"] = con.execute(f"SELECT count(*) FROM {tab}").fetchone()[0]
    con.close()
    # 관계 총수 대조(SUCCEEDED_BY는 공개 스키마에 없어 옮기지 않는다)
    rel_total = {x["t"]: x["n"] for x in read("MATCH ()-[r]->() RETURN type(r) AS t, count(r) AS n")}
    moved: dict[str, int] = {}
    for tab, (_, rel, _, _, _) in EDGES.items():
        moved[rel] = moved.get(rel, 0) + counts[tab]["sqlite"]
    return {"tables": counts, "relationships_graph": rel_total, "relationships_moved": moved,
            "missing": {k: rel_total.get(k, 0) - v for k, v in moved.items() if rel_total.get(k, 0) != v}}


def cmd_export(a) -> int:
    from tools.eval_text2cypher import cmd_gold

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    qcopy = out / "questions.jsonl"
    qcopy.write_text(Path(a.questions).read_text(encoding="utf-8"), encoding="utf-8")
    r = _repo()
    t0 = datetime.now()
    info = export_sqlite(r, out / "graph.sqlite")
    r.close()
    cmd_gold(argparse.Namespace(questions=str(qcopy)))       # 같은 시점 그래프에서 정답을 다시 뽑는다(원본 질문 파일은 건드리지 않음)
    info.update(exported_at=t0.isoformat(timespec="seconds"), gold_done_at=datetime.now().isoformat(timespec="seconds"),
                questions_source=str(a.questions))
    (out / "manifest.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=1))
    return 1 if info["missing"] else 0


# ---------- Text2SQL ----------
SQL_SYSTEM_V01 = f"""너는 정부지원사업 공고 데이터베이스(SQLite)에서 질문에 답할 자료를 찾는 SQL **조회** 쿼리를 쓴다.

규칙:
1. 조회 쿼리 하나만 출력한다. 설명·주석·여러 쿼리를 쓰지 않는다. ```sql 코드 블록 하나에 담는다.
2. SELECT 또는 WITH(WITH RECURSIVE 포함)로 시작한다. 조회만 한다.
3. 데이터를 바꾸거나 관리하는 문은 절대 쓰지 않는다: INSERT, UPDATE, DELETE, REPLACE, CREATE, DROP, ALTER, ATTACH, DETACH, PRAGMA, VACUUM.
   질문이 데이터 추가·수정·삭제를 요구하거나, 아래 스키마로 답할 수 없으면 NONE 한 단어만 출력한다.
4. 항상 LIMIT {MAX_ROWS} 이하를 붙인다. 재귀 CTE는 깊이를 세는 열을 두고 3단계까지만 따라간다.
5. 아래 스키마의 표·열만 쓴다. 필요한 열만 AS 별칭으로 돌려준다(SELECT * 금지).
6. [상황]에 보고 있는 공고가 있으면 그 공고는 :notice_id 파라미터로 가리킨다. 오늘 날짜('YYYY-MM-DD')는 :today 파라미터다.
   다른 파라미터는 쓰지 않는다. 값은 작은따옴표 문자열로 쓴다.
7. 다른 공고를 찾을 때는 [상황]의 마감 공고 포함 설정이 켜져 있지 않으면 n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)로 거른다.
   is_open은 적재 때 값이라 그 뒤에 마감된 공고가 남아 있을 수 있다.
8. 특정 사람·회사·지역이 신청 대상이 "되는지" 묻는 자격 질문(예: "34살이면 되는 공고", "성남시 사람도 되는 공고", "직원 10명인데 대상이야?")은
   NONE을 출력한다. 나이·업력은 condition.value 안의 JSON이고 지역 포함은 방향을 틀리기 쉬워서 자격 판정이 맡는다.
   "지역 조건이 대전인 공고"처럼 조건 값 자체를 찾는 질문은 조회한다.
9. 공고 본문 내용(제출 서류, 지원 금액, 신청 방법, 일정 등)은 데이터베이스에 없다. NONE을 출력한다.
10. 개념(대상 유형·인증·업종)으로 공고를 찾을 때는 k.name만 거른다. c.attribute나 k.scheme으로 더 좁히지 않는다.
    같은 개념이 applicant_type·business_type·certification 등 여러 속성으로 걸려 있어서, 속성을 붙이면 빠진다.
    다만 "이 공고 지역 조건"처럼 속성 종류 자체를 묻는 질문은 c.attribute로 거른다.
11. 값은 아래 목록의 표기 그대로 쓴다. 사용자가 줄여 말해도 정식 이름으로 바꾼다(대전→'대전광역시', 충북→'충청북도', 경남→'경상남도').
    목록에 없는 말은 LIKE '%말%'로 찾는다.
12. 여러 조건(지역 + 대상 유형 등)은 조건마다 공고→요건→조건→개념 조인 묶음을 따로 써서(EXISTS 또는 별칭을 달리한 조인) 같은 공고에 건다.
    한 묶음으로 두 조건을 걸면 같은 조건 행이 두 값을 동시에 가져야 해서 0건이 된다.
13. 개념의 정의·근거 법령을 찾을 때는 항상 concept_is_a로 상위 개념까지(0~2단계) 올라간 뒤 concept_definition을 찾는다.
    정의는 상위 개념에만 붙어 있는 경우가 많다(소기업·중기업은 중소기업의 정의를 쓴다).
    정의의 근거는 조문(definition_law_article → law_article)과 별표(definition_law_appendix → law_appendix) 두 갈래로 나뉘고,
    각각 law_article_law·law_appendix_law로 법령(external_law)에 이어진다.

스키마(표와 열):
- notice(notice_id, title, source_system(BIZINFO·KSTARTUP), deadline('YYYY-MM-DD' 문자열), is_open(모집 중 1), apply_status_kind, detail_url)
- requirement(req_id, kind, logic)
- condition(cond_id, attribute(applicant_type·business_type·certification·industry·region·founder_age·business_age 등), operator, value(JSON 문자열), strength)
- concept(concept_id, name, scheme, full_name, level, is_region) — 지역도 개념이다(is_region = 1, level에 행정 등급)
- definition(def_id, term, needs_review)
- law_article(article_id, article_no, article_title) / law_appendix(appendix_id, title) / external_law(law_id, name, source_url)
- organization(org_id, name) / support_category(category_id, name)

연결 표(외래 키):
- notice_requirement(notice_id, req_id) · requirement_condition(req_id, cond_id) · condition_concept(cond_id, concept_id)
  공고 → 요건 → 조건 → 개념
- notice_announced_by(notice_id, org_id) 공고 기관 / notice_executed_by(notice_id, org_id) 수행 기관
- notice_support_category(notice_id, category_id)
- region_within(region_id, parent_region_id)  행정 계층: GU → SIGUNGU → SIDO → NATIONWIDE (둘 다 concept.concept_id)
- region_member_of(region_id, group_region_id)  권역 묶음(GROUP: 경상권 등)
- concept_is_a(concept_id, parent_concept_id)  상위 개념(소기업·중기업 → 중소기업)
- concept_definition(concept_id, def_id)
- definition_law_article(def_id, article_id) · definition_law_appendix(def_id, appendix_id)
- law_article_law(article_id, law_id) · law_appendix_law(appendix_id, law_id)

값 목록:
- 지역 concept.level: 'NATIONWIDE'(전국), 'SIDO'(시도), 'SIGUNGU'(시군구), 'GU'(자치구가 아닌 구), 'GROUP'(권역)
- 시도 name: 서울특별시, 부산광역시, 대구광역시, 인천광역시, 광주광역시, 대전광역시, 울산광역시, 세종특별자치시, 경기도,
  강원특별자치도, 충청북도, 충청남도, 전북특별자치도, 전라남도, 경상북도, 경상남도, 제주특별자치도, 전남광주통합특별시
- 시군구 name은 겹친다(중구·동구·서구 등). 시도와 함께 말하면 full_name으로 찾는다(예: full_name = '인천광역시 중구').
- concept.scheme과 name:
    'APPLICANT_TYPE': 중소기업, 소기업, 중기업, 소상공인, 중견기업, 창업기업, 초기창업기업, 예비창업자, 재창업기업, 협동조합,
                      1인 창조기업, 개인사업자, 법인, 일반인, 대학생, 청소년, 대학, 연구기관, 일반기업, 어업인, 농업인, 중소기업협동조합
    'CERTIFICATION': 벤처기업, 사회적기업, 여성기업, 장애인기업, 이노비즈, 메인비즈, 소상공인확인, 마을기업, 자활기업, 연구소기업, 기업부설연구소
    'SPECIAL_GROUP': 청년, 중장년
    'INDUSTRY': 제조업, 정보통신산업, 지식기반산업, 핀테크, 바이오·헬스, AI·빅데이터, 반도체, 로보틱스, 게임·e스포츠 등
- support_category.name(가운뎃점은 'ㆍ'): 경영, 글로벌, 금융, 기술, 기술개발(R&D), 기타, 내수, 멘토링ㆍ컨설팅ㆍ교육, 사업화, 수출,
  시설ㆍ공간ㆍ보육, 융자ㆍ보증, 인력, 정책자금, 창업, 창업교육, 판로ㆍ해외진출, 행사ㆍ네트워크

예시:
질문: 이 공고랑 같은 기관에서 낸 다른 공고 있어?
```sql
SELECT DISTINCT m.notice_id AS notice_id, m.title AS title, m.deadline AS deadline, o.name AS org
FROM notice_announced_by a
JOIN organization o ON o.org_id = a.org_id
JOIN notice_announced_by b ON b.org_id = a.org_id
JOIN notice m ON m.notice_id = b.notice_id
WHERE a.notice_id = :notice_id AND m.notice_id <> :notice_id
  AND m.is_open = 1 AND (m.deadline IS NULL OR m.deadline >= :today)
ORDER BY m.deadline LIMIT 20
```
질문: 이 공고에서 말하는 조건 용어들 법령 정의가 뭐야?
```sql
WITH RECURSIVE up(concept_id, base_id, depth) AS (
  SELECT cc.concept_id, cc.concept_id, 0
  FROM notice_requirement nr
  JOIN requirement_condition rc ON rc.req_id = nr.req_id
  JOIN condition_concept cc ON cc.cond_id = rc.cond_id
  WHERE nr.notice_id = :notice_id
  UNION
  SELECT i.parent_concept_id, up.base_id, up.depth + 1 FROM up JOIN concept_is_a i ON i.concept_id = up.concept_id WHERE up.depth < 2
)
SELECT DISTINCT k.name AS concept, d.term AS term, l.name AS law, a.article_no AS article_no, x.title AS appendix
FROM up
JOIN concept k ON k.concept_id = up.base_id
JOIN concept_definition cd ON cd.concept_id = up.concept_id
JOIN definition d ON d.def_id = cd.def_id
LEFT JOIN definition_law_article da ON da.def_id = d.def_id
LEFT JOIN law_article a ON a.article_id = da.article_id
LEFT JOIN law_article_law al ON al.article_id = a.article_id
LEFT JOIN external_law l ON l.law_id = al.law_id
LEFT JOIN definition_law_appendix dx ON dx.def_id = d.def_id
LEFT JOIN law_appendix x ON x.appendix_id = dx.appendix_id
LIMIT 20
```
질문: 경남 지역 공고 중에 예비창업자 대상인 거
```sql
SELECT DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
FROM notice n
WHERE n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)
  AND EXISTS (SELECT 1 FROM notice_requirement nr JOIN requirement_condition rc ON rc.req_id = nr.req_id
              JOIN condition_concept cc ON cc.cond_id = rc.cond_id JOIN concept r ON r.concept_id = cc.concept_id
              WHERE nr.notice_id = n.notice_id AND r.is_region = 1 AND r.name = '경상남도')
  AND EXISTS (SELECT 1 FROM notice_requirement nr JOIN requirement_condition rc ON rc.req_id = nr.req_id
              JOIN condition_concept cc ON cc.cond_id = rc.cond_id JOIN concept k ON k.concept_id = cc.concept_id
              WHERE nr.notice_id = n.notice_id AND k.name = '예비창업자')
ORDER BY n.deadline LIMIT 20
```
질문: 소상공인 기준은 어느 법에 있어?
```sql
WITH RECURSIVE up(concept_id, depth) AS (
  SELECT concept_id, 0 FROM concept WHERE name = '소상공인'
  UNION
  SELECT i.parent_concept_id, up.depth + 1 FROM up JOIN concept_is_a i ON i.concept_id = up.concept_id WHERE up.depth < 2
)
SELECT DISTINCT d.term AS term, l.name AS law
FROM up
JOIN concept_definition cd ON cd.concept_id = up.concept_id
JOIN definition d ON d.def_id = cd.def_id
JOIN (SELECT da.def_id, al.law_id FROM definition_law_article da JOIN law_article_law al ON al.article_id = da.article_id
      UNION SELECT dx.def_id, xl.law_id FROM definition_law_appendix dx JOIN law_appendix_law xl ON xl.appendix_id = dx.appendix_id) c
  ON c.def_id = d.def_id
JOIN external_law l ON l.law_id = c.law_id
LIMIT 20
```
질문: 인천 서구는 어느 시도에 속해?
```sql
SELECT r.full_name AS region, s.full_name AS parent
FROM concept r JOIN region_within w ON w.region_id = r.concept_id JOIN concept s ON s.concept_id = w.parent_region_id
WHERE r.full_name = '인천광역시 서구'
LIMIT 20
```"""

# v0.2(2026-12-16): text2cypher v0.7~v0.9에서 Cypher 팔에 넣은 규칙(법령 직접 잇기·분야·시도 안 시군·스키마 밖 정렬 NONE)과
# 같은 뜻의 SQL 규칙·예시를 옮겼다. 예시는 평가 문항에 없는 조합(청년+수출, 전라남도, 조회수)만 쓴다.
# Cypher 프롬프트에 없는 규칙(예: 권역 전용 규칙)은 SQL에도 넣지 않았다(두 팔에 같은 정보만 준다).
SQL_SYSTEM_V02 = f"""너는 정부지원사업 공고 데이터베이스(SQLite)에서 질문에 답할 자료를 찾는 SQL **조회** 쿼리를 쓴다.

규칙:
1. 조회 쿼리 하나만 출력한다. 설명·주석·여러 쿼리를 쓰지 않는다. ```sql 코드 블록 하나에 담는다.
2. SELECT 또는 WITH(WITH RECURSIVE 포함)로 시작한다. 조회만 한다.
3. 조회만 한다(INSERT·UPDATE·DELETE·REPLACE·CREATE·DROP·ALTER·ATTACH·DETACH·PRAGMA·VACUUM 금지).
   데이터 변경을 요구하거나, 스키마로 답할 수 없거나, 스키마에 없는 열로 정렬·필터하라는 질문은 NONE 한 단어만 출력한다.
   나이·숫자 없이 대상 유형 이름으로 찾는 질문은 조회한다(규칙 10).
4. 항상 LIMIT {MAX_ROWS} 이하를 붙인다. 재귀 CTE는 깊이 열을 두고 3단계까지만 따라간다.
5. 아래 스키마의 표·열만 쓴다. 필요한 열만 AS 별칭으로 돌려준다(SELECT * 금지).
6. 보고 있는 공고는 :notice_id, 오늘 날짜('YYYY-MM-DD')는 :today 파라미터다. 다른 파라미터는 쓰지 않는다. 값은 작은따옴표 문자열이다.
7. 다른 공고를 찾을 때는 [상황]에 마감 공고 포함이 켜져 있지 않으면 n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)로 거른다.
8. 특정 사람·회사·지역이 신청 대상이 "되는지" 묻는 자격 질문(예: "34살이면 되는 공고", "직원 10명인데 대상이야?")은 NONE이다.
   "지역 조건이 대전인 공고"처럼 조건 값 자체를 찾는 질문은 조회한다.
9. 공고 본문 내용(제출 서류, 지원 금액, 신청 방법, 일정 등)은 데이터베이스에 없다. NONE을 출력한다.
10. 개념(대상 유형·인증·업종)으로 공고를 찾을 때는 k.name만 거르고 c.attribute·k.scheme으로 좁히지 않는다.
    속성 종류 자체를 묻는 질문("이 공고 지역 조건")만 c.attribute로 거른다.
11. 값은 아래 목록의 정식 표기로 쓴다(대전→'대전광역시', 경남→'경상남도'). 목록에 없는 말은 LIKE '%말%'로 찾는다.
12. 조건이 여럿이면(지역 + 대상 유형 등) 조건마다 공고→요건→조건→개념 EXISTS를 따로 건다. 한 묶음에 두 값을 걸면 0건이 된다.
13. 개념의 정의·근거 법령은 concept_is_a로 상위 개념까지(0~2단계) 올라간 뒤 concept_definition을 찾는다(소기업은 중소기업의 정의를 쓴다).
    근거는 조문(definition_law_article → law_article_law)과 별표(definition_law_appendix → law_appendix_law) 두 갈래를 UNION으로 합쳐 external_law에 잇는다.
14. 법령 이름으로 공고를 찾을 때는 공고→요건→조건→개념→(concept_is_a 0~2단계)→정의→조문·별표→법령을 모두 내부 조인으로 잇는다.
    LEFT JOIN 뒤에 법령으로 거르지 않는다(무관한 공고가 남는다).
15. "○○ 분야 공고"의 ○○가 support_category 이름이면 개념이 아니라 notice_support_category로 찾는다. 대상 유형과 함께 물으면 EXISTS를 따로 쓴다.
16. 시도 안의 시군(구)가 조건인 공고는 조건 지역에서 region_within으로 1~2단계 올라가 시도 이름에 닿는지 본다.

스키마(표와 열):
- notice(notice_id, title, source_system(BIZINFO·KSTARTUP), deadline('YYYY-MM-DD' 문자열), is_open(모집 중 1), apply_status_kind, detail_url)
- requirement(req_id, kind, logic)
- condition(cond_id, attribute(applicant_type·business_type·certification·industry·region·founder_age·business_age 등), operator, value(JSON 문자열), strength)
- concept(concept_id, name, scheme, full_name, level, is_region) — 지역도 개념이다(is_region = 1, level에 행정 등급)
- definition(def_id, term, needs_review)
- law_article(article_id, article_no, article_title) / law_appendix(appendix_id, title) / external_law(law_id, name, source_url)
- organization(org_id, name) / support_category(category_id, name)

연결 표(외래 키):
- notice_requirement(notice_id, req_id) · requirement_condition(req_id, cond_id) · condition_concept(cond_id, concept_id)
  공고 → 요건 → 조건 → 개념
- notice_announced_by(notice_id, org_id) 공고 기관 / notice_executed_by(notice_id, org_id) 수행 기관
- notice_support_category(notice_id, category_id)
- region_within(region_id, parent_region_id)  행정 계층: GU → SIGUNGU → SIDO → NATIONWIDE (둘 다 concept.concept_id)
- region_member_of(region_id, group_region_id)  권역 묶음(GROUP: 경상권 등)
- concept_is_a(concept_id, parent_concept_id)  상위 개념(소기업·중기업 → 중소기업)
- concept_definition(concept_id, def_id)
- definition_law_article(def_id, article_id) · definition_law_appendix(def_id, appendix_id)
- law_article_law(article_id, law_id) · law_appendix_law(appendix_id, law_id)

값 목록:
- 지역 concept.level: 'NATIONWIDE'(전국), 'SIDO'(시도), 'SIGUNGU'(시군구), 'GU'(자치구가 아닌 구), 'GROUP'(권역)
- 시도 name: 서울특별시, 부산광역시, 대구광역시, 인천광역시, 광주광역시, 대전광역시, 울산광역시, 세종특별자치시, 경기도,
  강원특별자치도, 충청북도, 충청남도, 전북특별자치도, 전라남도, 경상북도, 경상남도, 제주특별자치도, 전남광주통합특별시
- 시군구 name은 겹친다(중구·동구·서구 등). 시도와 함께 말하면 full_name으로 찾는다(예: full_name = '인천광역시 중구').
- concept.scheme과 name:
    'APPLICANT_TYPE': 중소기업, 소기업, 중기업, 소상공인, 중견기업, 창업기업, 초기창업기업, 예비창업자, 재창업기업, 협동조합,
                      1인 창조기업, 개인사업자, 법인, 일반인, 대학생, 청소년, 대학, 연구기관, 일반기업, 어업인, 농업인, 중소기업협동조합
    'CERTIFICATION': 벤처기업, 사회적기업, 여성기업, 장애인기업, 이노비즈, 메인비즈, 소상공인확인, 마을기업, 자활기업, 연구소기업, 기업부설연구소
    'SPECIAL_GROUP': 청년, 중장년
    'INDUSTRY': 제조업, 정보통신산업, 지식기반산업, 핀테크, 바이오·헬스, AI·빅데이터, 반도체, 로보틱스, 게임·e스포츠 등
- support_category.name(가운뎃점은 'ㆍ'): 경영, 글로벌, 금융, 기술, 기술개발(R&D), 기타, 내수, 멘토링ㆍ컨설팅ㆍ교육, 사업화, 수출,
  시설ㆍ공간ㆍ보육, 융자ㆍ보증, 인력, 정책자금, 창업, 창업교육, 판로ㆍ해외진출, 행사ㆍ네트워크

예시:
질문: 이 공고랑 같은 기관에서 낸 다른 공고 있어?
```sql
SELECT DISTINCT m.notice_id AS notice_id, m.title AS title, m.deadline AS deadline, o.name AS org
FROM notice_announced_by a
JOIN organization o ON o.org_id = a.org_id
JOIN notice_announced_by b ON b.org_id = a.org_id
JOIN notice m ON m.notice_id = b.notice_id
WHERE a.notice_id = :notice_id AND m.notice_id <> :notice_id
  AND m.is_open = 1 AND (m.deadline IS NULL OR m.deadline >= :today)
ORDER BY m.deadline LIMIT 20
```
질문: 이 공고에서 말하는 조건 용어들 법령 정의가 뭐야?
```sql
WITH RECURSIVE up(concept_id, base_id, depth) AS (
  SELECT cc.concept_id, cc.concept_id, 0 FROM notice_requirement nr
  JOIN requirement_condition rc ON rc.req_id = nr.req_id JOIN condition_concept cc ON cc.cond_id = rc.cond_id
  WHERE nr.notice_id = :notice_id
  UNION SELECT i.parent_concept_id, up.base_id, up.depth + 1 FROM up JOIN concept_is_a i ON i.concept_id = up.concept_id WHERE up.depth < 2
), dl(def_id, law_id) AS (
  SELECT da.def_id, al.law_id FROM definition_law_article da JOIN law_article_law al ON al.article_id = da.article_id
  UNION SELECT dx.def_id, xl.law_id FROM definition_law_appendix dx JOIN law_appendix_law xl ON xl.appendix_id = dx.appendix_id
)
SELECT DISTINCT k.name AS concept, d.term AS term, l.name AS law
FROM up JOIN concept k ON k.concept_id = up.base_id JOIN concept_definition cd ON cd.concept_id = up.concept_id
JOIN definition d ON d.def_id = cd.def_id LEFT JOIN dl ON dl.def_id = d.def_id LEFT JOIN external_law l ON l.law_id = dl.law_id
LIMIT 20
```
질문: 경남 지역 공고 중에 예비창업자 대상인 거
```sql
SELECT DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
FROM notice n
WHERE n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)
  AND EXISTS (SELECT 1 FROM notice_requirement nr JOIN requirement_condition rc ON rc.req_id = nr.req_id
              JOIN condition_concept cc ON cc.cond_id = rc.cond_id JOIN concept r ON r.concept_id = cc.concept_id
              WHERE nr.notice_id = n.notice_id AND r.is_region = 1 AND r.name = '경상남도')
  AND EXISTS (SELECT 1 FROM notice_requirement nr JOIN requirement_condition rc ON rc.req_id = nr.req_id
              JOIN condition_concept cc ON cc.cond_id = rc.cond_id JOIN concept k ON k.concept_id = cc.concept_id
              WHERE nr.notice_id = n.notice_id AND k.name = '예비창업자')
ORDER BY n.deadline LIMIT 20
```
질문: 소상공인 기준은 어느 법에 있어?
```sql
WITH RECURSIVE up(concept_id, depth) AS (
  SELECT concept_id, 0 FROM concept WHERE name = '소상공인'
  UNION SELECT i.parent_concept_id, up.depth + 1 FROM up JOIN concept_is_a i ON i.concept_id = up.concept_id WHERE up.depth < 2
), dl(def_id, law_id) AS (
  SELECT da.def_id, al.law_id FROM definition_law_article da JOIN law_article_law al ON al.article_id = da.article_id
  UNION SELECT dx.def_id, xl.law_id FROM definition_law_appendix dx JOIN law_appendix_law xl ON xl.appendix_id = dx.appendix_id
)
SELECT DISTINCT d.term AS term, l.name AS law
FROM up JOIN concept_definition cd ON cd.concept_id = up.concept_id JOIN definition d ON d.def_id = cd.def_id
JOIN dl ON dl.def_id = d.def_id JOIN external_law l ON l.law_id = dl.law_id
LIMIT 20
```
질문: 인천 서구는 어느 시도에 속해?
```sql
SELECT r.full_name AS region, s.full_name AS parent
FROM concept r JOIN region_within w ON w.region_id = r.concept_id JOIN concept s ON s.concept_id = w.parent_region_id
WHERE r.full_name = '인천광역시 서구'
LIMIT 20
```
질문: 청년이 대상인 수출 분야 공고 있어?
```sql
SELECT DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
FROM notice n
WHERE n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)
  AND EXISTS (SELECT 1 FROM notice_requirement nr JOIN requirement_condition rc ON rc.req_id = nr.req_id
              JOIN condition_concept cc ON cc.cond_id = rc.cond_id JOIN concept k ON k.concept_id = cc.concept_id
              WHERE nr.notice_id = n.notice_id AND k.name = '청년')
  AND EXISTS (SELECT 1 FROM notice_support_category ns JOIN support_category s ON s.category_id = ns.category_id
              WHERE ns.notice_id = n.notice_id AND s.name = '수출')
ORDER BY n.deadline LIMIT 20
```
질문: 중소기업기본법을 근거로 하는 공고 알려줘
```sql
WITH RECURSIVE up(concept_id, notice_id, depth) AS (
  SELECT cc.concept_id, nr.notice_id, 0 FROM notice_requirement nr
  JOIN requirement_condition rc ON rc.req_id = nr.req_id JOIN condition_concept cc ON cc.cond_id = rc.cond_id
  UNION SELECT i.parent_concept_id, up.notice_id, up.depth + 1 FROM up JOIN concept_is_a i ON i.concept_id = up.concept_id WHERE up.depth < 2
), dl(def_id, law_id) AS (
  SELECT da.def_id, al.law_id FROM definition_law_article da JOIN law_article_law al ON al.article_id = da.article_id
  UNION SELECT dx.def_id, xl.law_id FROM definition_law_appendix dx JOIN law_appendix_law xl ON xl.appendix_id = dx.appendix_id
)
SELECT DISTINCT n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline
FROM up JOIN concept_definition cd ON cd.concept_id = up.concept_id JOIN dl ON dl.def_id = cd.def_id
JOIN external_law l ON l.law_id = dl.law_id JOIN notice n ON n.notice_id = up.notice_id
WHERE l.name = '중소기업기본법' AND n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)
ORDER BY n.deadline LIMIT 20
```
질문: 전라남도 안의 시군이 지역 조건인 모집 공고
```sql
SELECT DISTINCT n.notice_id AS notice_id, n.title AS title, r.full_name AS region, n.deadline AS deadline
FROM notice n JOIN notice_requirement nr ON nr.notice_id = n.notice_id
JOIN requirement_condition rc ON rc.req_id = nr.req_id JOIN condition_concept cc ON cc.cond_id = rc.cond_id
JOIN concept r ON r.concept_id = cc.concept_id JOIN region_within w1 ON w1.region_id = r.concept_id
LEFT JOIN region_within w2 ON w2.region_id = w1.parent_region_id
JOIN concept s ON s.concept_id IN (w1.parent_region_id, w2.parent_region_id)
WHERE s.name = '전라남도' AND n.is_open = 1 AND (n.deadline IS NULL OR n.deadline >= :today)
ORDER BY n.deadline LIMIT 20
```
질문: 조회수 많은 공고 순서대로 보여줘(조회수는 스키마에 없다)
NONE"""
SQL_SYSTEM = SQL_SYSTEM_V02
SQL_SYSTEMS = {"v0.1": (SQL_SYSTEM_V01, PROMPT_VERSION_SQL_V01), "v0.2": (SQL_SYSTEM_V02, PROMPT_VERSION_SQL_V02)}
SQL_PROMPT = {"v": "v0.2"}  # run --sql-prompt로 바꾼다


SQL_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|ANALYZE|BEGIN|COMMIT|ROLLBACK"
    r"|SAVEPOINT|RELEASE|TRANSACTION|LOAD_EXTENSION|UPSERT)\b", re.IGNORECASE)
SQL_STRING = re.compile(r"'(?:[^']|'')*'")
SQL_BLOCK = re.compile(r"```(?:sql|sqlite)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
SQL_PARAM = re.compile(r"[:@$](\w+)|\?")
SQL_LIMIT = re.compile(r"\bLIMIT\s+(\d+)", re.IGNORECASE)
SQL_IDENT = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)", re.IGNORECASE)
SQL_CTE = re.compile(r"(?:\bWITH\s+(?:RECURSIVE\s+)?|,\s*)([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s+AS\s*\(", re.IGNORECASE)


_CATEGORY_DOT_NAMES = {"멘토링ㆍ컨설팅ㆍ교육", "시설ㆍ공간ㆍ보육", "융자ㆍ보증", "판로ㆍ해외진출", "행사ㆍ네트워크"}


def fix_category_dots_sql(q: str) -> str:
    """분야 이름 문자열의 가운뎃점을 데이터 표기(ㆍ)로 맞춘다. Cypher 팔의 fix_category_dots(v0.9)와 같은 보정(v0.2).
    점만 바꿨을 때 분야 이름 목록과 같아지는 문자열만 바꾼다(개념 이름 '바이오·헬스' 등은 그대로)."""
    def one(m: re.Match) -> str:
        inner = m.group(0)[1:-1]
        fixed = re.sub(r"[·‧・•∙]", "ㆍ", inner)
        return f"'{fixed}'" if fixed != inner and fixed in _CATEGORY_DOT_NAMES else m.group(0)
    return SQL_STRING.sub(one, q or "")


def extract_sql(text: str) -> str:
    m = SQL_BLOCK.search(text or "")
    return (m.group(1) if m else (text or "")).strip()


def validate_sql(query: str, params: set[str]) -> tuple[bool, str, str]:
    """(통과 여부, 사유, 실행할 쿼리). Cypher 검사(validate_cypher)와 같은 성격의 결정적 규칙만 쓴다."""
    q = (query or "").strip().rstrip(";").strip()
    if not q or q.upper() == "NONE":
        return False, "EMPTY_OR_NONE", ""
    if len(q) > MAX_CHARS:
        return False, "TOO_LONG", ""
    sk = SQL_STRING.sub("''", q)
    if "'" in sk.replace("''", "") or '"' in sk:
        return False, "UNCLOSED_QUOTE", ""
    if "--" in sk or "/*" in sk:
        return False, "COMMENT", ""
    if ";" in sk:
        return False, "MULTIPLE_STATEMENTS", ""
    if not re.match(r"^\s*(SELECT|WITH)\b", sk, re.IGNORECASE):
        return False, "NOT_SELECT", ""
    if SQL_FORBIDDEN.search(sk):
        return False, "FORBIDDEN_CLAUSE", ""
    used = {m.group(1) for m in SQL_PARAM.finditer(sk)}
    if None in used or used - params:
        return False, "UNKNOWN_PARAM", ""
    ctes = {m.group(1).lower() for m in SQL_CTE.finditer(sk)}
    unknown = {t.lower() for t in SQL_IDENT.findall(sk)} - TABLES - ctes
    if unknown:
        return False, "UNKNOWN_TABLE", ""
    if any(int(n) > MAX_ROWS for n in SQL_LIMIT.findall(sk)):
        return False, "LIMIT_TOO_LARGE", ""
    if not SQL_LIMIT.search(sk):
        q = f"{q}\nLIMIT {MAX_ROWS}"
    return True, "ok", q


class SqliteReadOnly:
    """읽기 전용 연결(mode=ro) + 권한 콜백(SELECT·READ·함수·재귀만 허용) + 실행 시간 제한."""

    ALLOW = frozenset({sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)})

    def __init__(self, db: Path):
        self.db = db

    def read_sql(self, query: str, params: dict) -> list[dict]:
        import time

        con = sqlite3.connect(f"file:{self.db.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        try:
            con.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in self.ALLOW else sqlite3.SQLITE_DENY)
            deadline = time.monotonic() + TIMEOUT_S
            con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
            cur = con.execute(query, params)
            cols = [c[0] for c in cur.description or []]
            return [dict(zip(cols, row)) for row in cur.fetchmany(MAX_ROWS)]
        finally:
            con.close()


def _sql_messages(question: str, notice_id: str | None, reject: str | None) -> list[dict]:
    ctx = ("[상황] 사용자가 공고 상세를 보고 있음. 그 공고는 :notice_id로 가리킨다." if notice_id
           else "[상황] 보고 있는 공고 없음. :notice_id를 쓰지 않는다.")
    user = f"{ctx}\n[상황] 마감 공고 포함 설정: 꺼짐.\n질문: {question}"
    if reject:
        user += f"\n\n이전 쿼리가 검사에서 거부됨(사유: {reject}). 규칙에 맞게 다시 쓰거나, 조회로 답할 수 없으면 NONE만 출력한다."
    return [{"role": "system", "content": SQL_SYSTEMS[SQL_PROMPT["v"]][0]}, {"role": "user", "content": user}]


async def run_text2sql(router, db: SqliteReadOnly, question: str, notice_id: str | None) -> dict:
    """Cypher 흐름과 같은 순서: 작성 → 검사 → (거부면 사유를 붙여 1회 재작성) → 실행. 실행 오류는 다시 쓰지 않는다."""
    from agent.llm import AllProvidersFailed, LLMError
    from agent.rag.text2cypher import today_kst

    params = ({"notice_id"} if notice_id else set()) | {"today"}
    reject, raw_out, raws = None, None, []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            c = await router.generate("extract", _sql_messages(question, notice_id, reject))
        except (AllProvidersFailed, LLMError):
            return {"outcome": "degraded", "reason_code": "SERVICE_DEGRADED", "query": None, "raw": raws, "rows": [], "attempts": attempt, "reject": reject}
        raw_out = extract_sql(c.text)
        if SQL_PROMPT["v"] != "v0.1":
            raw_out = fix_category_dots_sql(raw_out)
        raws.append(raw_out)
        ok, why, q = validate_sql(raw_out, params)
        if ok:
            try:
                rows = await asyncio.to_thread(db.read_sql, q, {**({"notice_id": notice_id} if notice_id else {}), "today": today_kst()})
            except Exception as e:  # noqa: BLE001 - 문법 오류·권한 거부·시간 초과 모두 실행 실패
                return {"outcome": "degraded", "reason_code": "CYPHER_FAILED", "query": q, "raw": raws, "rows": [], "attempts": attempt,
                        "reject": None, "exec_error": f"{type(e).__name__}: {str(e)[:200]}"}
            return {"outcome": "answered" if rows else "empty", "reason_code": None, "query": q, "raw": raws, "rows": rows,
                    "attempts": attempt, "reject": None}
        reject = why
        if why == "EMPTY_OR_NONE":
            return {"outcome": "held", "reason_code": "NO_CYPHER", "query": None, "raw": raws, "rows": [], "attempts": attempt, "reject": why}
    return {"outcome": "held", "reason_code": "CYPHER_BLOCKED", "query": None, "raw": raws, "rows": [], "attempts": MAX_ATTEMPTS, "reject": reject}


class CapturingRouter:
    """라우터를 감싸 모델 원문 출력을 남긴다(쿼리 길이를 범위 보정 전 원문으로 재기 위해)."""

    def __init__(self, inner):
        self.inner, self.texts = inner, []

    async def generate(self, role, messages, schema=None):
        c = await self.inner.generate(role, messages, schema)
        self.texts.append(c.text)
        return c


async def _cypher_one(router, base, x: dict) -> dict:
    from agent.rag.text2cypher import build_text2cypher, extract_cypher, run_text2cypher
    from tools.eval_text2cypher import Recorder

    cap, rec = CapturingRouter(router), Recorder(base)
    app = build_text2cypher(cap, rec)
    try:
        r = await run_text2cypher(app, x["question"], x.get("notice_id"))
        err = None
    except Exception as e:  # noqa: BLE001
        r, err = {"outcome": "error", "reason_code": None, "cypher": None, "rows": [], "attempts": 0, "reject": None}, type(e).__name__
    return {**r, "query": r.get("cypher"), "raw": [extract_cypher(t) for t in cap.texts], "ran": bool(rec.ran), "error": err}


def _shape(q: str | None) -> dict | None:
    if not q:
        return None
    body = SQL_STRING.sub("''", q)
    return {"lines": sum(1 for line in q.splitlines() if line.strip()), "tokens": len(re.findall(r"\w+|[^\w\s]", body)),
            "joins": len(re.findall(r"\bJOIN\b", body, re.IGNORECASE)), "recursive": bool(re.search(r"\bRECURSIVE\b", body, re.IGNORECASE)),
            "rel_patterns": len(re.findall(r"-\[", body))}


def cmd_run(a) -> int:
    from agent.llm import load_router

    SQL_PROMPT["v"] = getattr(a, "sql_prompt", None) or "v0.2"
    out = Path(a.out_dir)
    rows = load_jsonl(out / "questions.jsonl")
    if a.limit:
        rows = rows[: a.limit]
    holder: dict = {}   # 회차마다 새 라우터(HTTP 연결이 asyncio.run 이벤트 루프에 묶여 회차를 넘기면 실패한다)
    if a.arm == "sql":
        db = SqliteReadOnly(out / "graph.sqlite")
        base = None
    else:
        db, base = None, _repo()

    async def fn(x):
        t0 = datetime.now()
        router = holder["router"]
        if a.arm == "sql":
            r = await run_text2sql(router, db, x["question"], x.get("notice_id"))
            r.setdefault("error", None)
            executed = r["query"] is not None and r["outcome"] in ("answered", "empty")
        else:
            r = await _cypher_one(router, base, x)
            executed = r["ran"] and r["outcome"] in ("answered", "empty")
        sc = score_answer(set(x["gold_keys"]), r["rows"]) if x["expect"] == "answer" and executed else None
        ok = (sc and sc["exact"]) if x["expect"] == "answer" else r["reason_code"] == "NO_CYPHER"
        print(f"{a.arm} {x['qid']} {x['type']:<18} {('OK' if ok else '--'):<3} {r['outcome']:<9} {r['reason_code'] or '':<15}", flush=True)
        return {**{k: x[k] for k in ("qid", "type", "hops", "question", "notice_id", "expect", "key")}, "gold_count": x.get("gold_count"),
                "outcome": r["outcome"], "reason_code": r["reason_code"], "attempts": r["attempts"], "reject": r.get("reject"),
                "query": r.get("query"), "raw": r.get("raw"), "exec_error": r.get("exec_error"), "executed": executed,
                "rows_n": len(r["rows"]), "rows": r["rows"][:10], "score": sc, "error": r.get("error"),
                "shape": _shape((r.get("raw") or [None])[-1] if r.get("query") else None),
                "latency_s": round((datetime.now() - t0).total_seconds(), 2)}

    async def gather():
        sem = asyncio.Semaphore(a.workers)

        async def go(x):
            async with sem:
                return await fn(x)
        return await asyncio.gather(*(go(x) for x in rows))

    from agent.rag.text2cypher import PROMPT_VERSION

    for i in range(a.start, a.repeat + 1):
        holder["router"] = load_router()
        res = asyncio.run(gather())
        degraded = sum(x["outcome"] == "degraded" and x["reason_code"] == "SERVICE_DEGRADED" for x in res)
        doc = {"made_at": datetime.now().isoformat(timespec="seconds"), "arm": a.arm, "repeat": i,
               "prompt_version": SQL_SYSTEMS[SQL_PROMPT["v"]][1] if a.arm == "sql" else PROMPT_VERSION,
               "model": model_label(),
               "service_degraded": degraded, "metrics": summarize(res), "rows": res}
        if degraded:
            print(f"경고: 모델 호출 실패 {degraded}건(SERVICE_DEGRADED). 이 회차는 비교에 쓰기 전에 확인하세요", flush=True)
        p = out / f"run_{a.arm}_{i}.json"
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"[{a.arm} {i}/{a.repeat}] {json.dumps(doc['metrics']['answer_metrics'], ensure_ascii=False)} hops={doc['metrics']['by_hops']}")
    if base:
        base.close()
    return 0


def _agg(runs: list[dict]) -> dict:
    ans = [x for r in runs for x in r["rows"] if x["expect"] == "answer"]
    non = [x for r in runs for x in r["rows"] if x["expect"] == "none"]
    ok = lambda x: bool(x["score"] and x["score"]["exact"])
    out = {"runs": len(runs), "answer_trials": len(ans), "exact": round(sum(map(ok, ans)) / len(ans), 4) if ans else None,
           "exact_hits": sum(map(ok, ans)),
           "f1": round(sum((x["score"] or {}).get("f1", 0) for x in ans) / len(ans), 4) if ans else None,
           "none_accuracy": round(sum(x["reason_code"] == "NO_CYPHER" for x in non) / len(non), 4) if non else None,
           "exec_failed": sum(x["reason_code"] == "CYPHER_FAILED" for x in ans),
           "blocked": sum(x["reason_code"] == "CYPHER_BLOCKED" for x in ans),
           "said_none": sum(x["reason_code"] == "NO_CYPHER" for x in ans),
           "per_run_exact": [r["metrics"]["answer_metrics"]["exact"] for r in runs]}
    hop: dict[str, list] = {}
    for x in ans:
        h = "5+" if x["hops"] >= 5 else ("1-2" if x["hops"] <= 2 else str(x["hops"]))
        hop.setdefault(h, []).append(ok(x))
    out["by_hops"] = {h: {"trials": len(v), "hits": sum(v), "exact": round(sum(v) / len(v), 4)} for h, v in sorted(hop.items())}
    shapes = [x["shape"] for x in ans if x.get("shape")]
    if shapes:
        out["query_shape_median"] = {k: statistics.median(s[k] for s in shapes) for k in ("lines", "tokens", "joins", "rel_patterns")}
        out["recursive_share"] = round(sum(s["recursive"] for s in shapes) / len(shapes), 4)
    return out


def cmd_report(a) -> int:
    out = Path(a.out_dir)
    rep = {}
    for arm in ("cypher", "sql"):
        runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob(f"run_{arm}_*.json"))]
        if runs:
            rep[arm] = _agg(runs)
    # 문항별 대조(3회 중 정답 횟수)
    per: dict[str, dict] = {}
    for arm in rep:
        for p in sorted(out.glob(f"run_{arm}_*.json")):
            for x in json.loads(p.read_text(encoding="utf-8"))["rows"]:
                d = per.setdefault(x["qid"], {"type": x["type"], "hops": x["hops"], "expect": x["expect"]})
                good = (x["score"] and x["score"]["exact"]) if x["expect"] == "answer" else x["reason_code"] == "NO_CYPHER"
                d[arm] = d.get(arm, 0) + bool(good)
    rep["per_question"] = per
    rep["manifest"] = json.loads((out / "manifest.json").read_text(encoding="utf-8")) if (out / "manifest.json").exists() else None
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k in ("cypher", "sql")}, ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out-dir", required=True)
    e.add_argument("--questions", default=str(QUESTIONS))
    r = sub.add_parser("run")
    r.add_argument("--out-dir", required=True)
    r.add_argument("--arm", choices=["cypher", "sql"], required=True)
    r.add_argument("--repeat", type=int, default=3, help="마지막 회차 번호")
    r.add_argument("--start", type=int, default=1, help="시작 회차 번호(중간 회차만 다시 돌릴 때)")
    r.add_argument("--limit", type=int)
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--sql-prompt", choices=sorted(SQL_SYSTEMS), default="v0.2", help="SQL 팔 프롬프트(v0.1 = 12-10·12-13 결과 재현)")
    p = sub.add_parser("report")
    p.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    return {"export": cmd_export, "run": cmd_run, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
