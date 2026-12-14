"""Neo4j Aura 읽기 전용 저장소(기초 설계서 §4.5 Multi-hop 질의, §7 계층 확장·경로·정의).

적재된 그래프(docs/LOAD_Neo4j_적재기록_v0.1.md)를 요청 시점에 읽는다. 쓰기 질의는 두지 않는다(세션을 READ_ACCESS로 연다).
- region_paths: 사용자 지역에서 조건 지역까지 WITHIN·MEMBER_OF 경로(최대 3 hop). 판정 근거 경로로 보낸다
- region_candidates: 사용자 지역으로 지역 조건을 충족(SAT)·미확인(UNK)하는 모집 중 공고(후보 검색의 정형 조건)
- notice_subgraph: 공고 → 요건 → 조건 → 개념(→ 지역 경로) → 정의 → 조문 → 법령. 그래프 화면(GET /api/graph/path)용
- definitions: 개념에 연결된 정의·법령 조문·별표(fetch_definition). 모델이 법령을 외워 답하지 않게 원문 위치를 준다
- evidence: 공고들의 조건별 판정 근거 카드(지역 경로 + 정의 + 조문·별표)를 질의 한 번으로 돌려준다.
  trace_path·fetch_definition이 따로 묻던 것을 합쳐 Aura 왕복을 2번에서 1번으로 줄인다(E1 실험,
  docs/ontology/BASELINE_SQL_그래프_비교측정결과_v0.1.md 7절)

판정은 여기서 하지 않는다. 판정은 규칙 평가기(ADR-12)가 하고, 이 저장소는 경로·정의를 근거로 붙인다.
"""
from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger("jiwongak.graph")
MAX_HOPS = 3


def _today() -> str:
    """모집 중 판단에 쓰는 오늘(한국 날짜). Aura의 is_open은 적재 때 값이라 마감일로 한 번 더 거른다(2026-12-03)."""
    from tools.graphrag.clock import today_kst

    return today_kst().isoformat()

# 정의가 인용한 조항(조문 또는 별표)을 같은 필드로 돌려준다. 별표는 article_no를 "[별표 1]"처럼 만든다
PROVISION = """CASE WHEN a IS NULL THEN null WHEN a:LawAppendix THEN 'LawAppendix' ELSE 'LawArticle' END AS provision_kind,
               coalesce(a.article_id, a.appendix_id) AS article_id,
               CASE WHEN a:LawAppendix THEN '[' + coalesce(a.table_kind, '별표') + ' ' + coalesce(toString(toInteger(a.table_no)), a.table_no) + ']'
                    ELSE a.article_no END AS article_no,
               coalesce(a.article_title, a.title) AS article_title"""

Q_REGIONS = """MATCH (r:Region) RETURN r.concept_id AS id, r.name AS name, r.full_name AS full_name, r.level AS level,
               r.parent_region_id AS parent ORDER BY r.region_code"""
Q_PATHS = f"""MATCH p=(u:Concept {{concept_id: $u}})-[:WITHIN|MEMBER_OF*0..{MAX_HOPS}]->(t:Concept)
              WHERE t.concept_id IN $targets
              RETURN t.concept_id AS target, [n IN nodes(p) | {{id: n.concept_id, name: n.name}}] AS nodes,
                     [r IN relationships(p) | type(r)] AS rels,
                     [r IN relationships(p) | {{type: type(r), evidence: r.evidence, source: r.source,
                         source_field: r.source_field, basis: r.basis, article_ref: r.article_ref}}] AS edge_evidence
              ORDER BY length(p)"""
Q_SAT = f"""MATCH (u:Concept {{concept_id: $u}})-[:WITHIN|MEMBER_OF*0..{MAX_HOPS}]->(:Concept)<-[:ABOUT]-(:Condition {{attribute: 'region'}})
            <-[:HAS_CONDITION]-(:Requirement)<-[:HAS_REQUIREMENT]-(n:Notice {{is_open: true}})
            WHERE n.deadline IS NULL OR n.deadline >= $today RETURN DISTINCT n.notice_id AS id"""
Q_UNK = f"""MATCH (t:Concept)-[:WITHIN|MEMBER_OF*1..{MAX_HOPS}]->(:Concept {{concept_id: $u}}) MATCH (t)<-[:ABOUT]-(:Condition {{attribute: 'region'}})
            <-[:HAS_CONDITION]-(:Requirement)<-[:HAS_REQUIREMENT]-(n:Notice {{is_open: true}})
            WHERE n.deadline IS NULL OR n.deadline >= $today RETURN DISTINCT n.notice_id AS id"""
Q_NATIONWIDE = """MATCH (:Concept {concept_id: 'REGION:NATIONWIDE'})<-[:ABOUT]-(:Condition {attribute: 'region'})
                  <-[:HAS_CONDITION]-(:Requirement)<-[:HAS_REQUIREMENT]-(n:Notice {is_open: true})
                  WHERE n.deadline IS NULL OR n.deadline >= $today RETURN DISTINCT n.notice_id AS id"""
Q_NOTICE = """MATCH (n:Notice {notice_id: $nid})
              OPTIONAL MATCH (n)-[:HAS_REQUIREMENT]->(q:Requirement)-[:HAS_CONDITION]->(c:Condition)
              OPTIONAL MATCH (c)-[:ABOUT]->(k:Concept)
              RETURN n {.notice_id, .title, .detail_url, .fetched_at, .source_system} AS notice,
                     q {.req_id, .logic, .logic_basis, .kind, .status} AS req,
                     c {.cond_id, .attribute, .operator, .value, .strength, .reviewed} AS cond,
                     k {.concept_id, .name, .scheme} AS concept"""
Q_DEFS = f"""MATCH (k:Concept)-[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)
            WHERE k.concept_id IN $ids
            OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle|LawAppendix)-[:PART_OF]->(l:ExternalLaw)
            RETURN k.concept_id AS concept, k2.concept_id AS defined_concept, k2.name AS defined_name, d.def_id AS def_id, d.term AS term,
                   d.needs_review AS needs_review, {PROVISION},
                   l.law_id AS law_id, l.name AS law_name, l.source_url AS law_url"""


def _tag(q: str, kind: str) -> str:
    """공고 id 질의를 (종류, id)로 바꾼다. 후보 질의를 하나로 합칠 때 쓴다."""
    assert q.count("RETURN DISTINCT n.notice_id AS id") == 1
    return q.replace("RETURN DISTINCT n.notice_id AS id", f"RETURN '{kind}' AS kind, n.notice_id AS id")


# 후보 검색의 지역 조건(전국·충족·미확인)을 질의 한 번으로. 예전에는 3번 왕복했다. $u가 null이면 전국만 나온다
Q_CANDIDATES = "CALL () {\n" + "\nUNION\n".join(_tag(q, k) for q, k in ((Q_NATIONWIDE, "nationwide"), (Q_SAT, "sat"), (Q_UNK, "unk"))) \
    + "\n}\nRETURN kind, id"


Q_COND_PATHS = f"""MATCH (u:Concept {{concept_id: $u}})
                   MATCH (c:Condition)-[:ABOUT]->(t:Concept) WHERE c.cond_id IN $cids AND c.attribute = 'region'
                   OPTIONAL MATCH p=(u)-[:WITHIN|MEMBER_OF*0..{MAX_HOPS}]->(t)
                   WITH c, t, p ORDER BY length(p)
                   WITH c, t, head(collect(p)) AS p
                   RETURN c.cond_id AS cond_id, t.concept_id AS target, t.name AS target_name,
                          CASE WHEN p IS NULL THEN null ELSE [n IN nodes(p) | {{id: n.concept_id, name: n.name}}] END AS nodes,
                          CASE WHEN p IS NULL THEN null ELSE [r IN relationships(p) | type(r)] END AS rels,
                          CASE WHEN p IS NULL THEN null ELSE [r IN relationships(p) | {{type: type(r), evidence: r.evidence,
                              source: r.source, source_field: r.source_field, basis: r.basis, article_ref: r.article_ref}}] END AS edge_evidence"""
Q_NOTICE_DEFS = f"""MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(c:Condition)-[:ABOUT]->(k:Concept)
                   -[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)
                   WHERE n.notice_id IN $ids
                   OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle|LawAppendix)-[:PART_OF]->(l:ExternalLaw)
                   RETURN n.notice_id AS notice_id, c.cond_id AS cond_id, k.name AS concept, k2.name AS defined_concept,
                          d.def_id AS def_id, d.term AS term, d.needs_review AS needs_review, {PROVISION},
                          l.name AS law_name, l.source_url AS law_url"""
# 판정 근거 카드: 조건·개념마다 사용자 지역에서의 가장 짧은 경로(지역 조건만)와 정의 → 조문·별표 근거를 한 번에
Q_EVIDENCE = f"""MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(c:Condition)-[:ABOUT]->(k:Concept)
                WHERE n.notice_id IN $ids
                OPTIONAL MATCH p=(:Concept {{concept_id: $u}})-[:WITHIN|MEMBER_OF*0..{MAX_HOPS}]->(k) WHERE c.attribute = 'region'
                WITH n, c, k, p ORDER BY length(p)
                WITH n, c, k, head(collect(p)) AS p
                OPTIONAL MATCH (k)-[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)
                OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle|LawAppendix)-[:PART_OF]->(l:ExternalLaw)
                WITH n, c, k, p, k2, d, l, {PROVISION}
                RETURN n.notice_id AS notice_id, c.cond_id AS cond_id, c.attribute AS attribute, k.concept_id AS target, k.name AS concept,
                       CASE WHEN p IS NULL THEN null ELSE [x IN nodes(p) | {{id: x.concept_id, name: x.name}}] END AS nodes,
                       CASE WHEN p IS NULL THEN null ELSE [r IN relationships(p) | type(r)] END AS rels,
                       CASE WHEN p IS NULL THEN null ELSE [r IN relationships(p) | {{type: type(r), evidence: r.evidence,
                           source: r.source, source_field: r.source_field, basis: r.basis, article_ref: r.article_ref}}] END AS edge_evidence,
                       collect(DISTINCT CASE WHEN d IS NULL THEN null ELSE {{def_id: d.def_id, term: d.term, defined_concept: k2.name,
                           needs_review: d.needs_review, law_name: l.name, law_url: l.source_url, provision_kind: provision_kind,
                           article_id: article_id, article_no: article_no, article_title: article_title}} END) AS basis
                ORDER BY notice_id, cond_id, concept"""


# 검색 그래프 신호 색인(agent/rag/graph_boost.py, 2026-12-14). 시작 때 한 번 읽는다. 질문마다 묻지 않는다.
# 공고 → 요건 → 조건 → 개념만 본다. 파일 버전은 자식 조건(HAS_CHILD)도 따라가지만 지금 내보내기·Aura 모두 그 관계가 없다
# (없는 관계 이름을 쓰면 Aura가 시작할 때마다 경고를 낸다). 생기면 여기에 -[:HAS_CHILD*0..3]->를 더한다.
Q_BOOST = {
    "concepts": """MATCH (k:Concept) RETURN k.concept_id AS id, k.name AS name, (k:Region OR k.scheme = 'REGION') AS region""",
    "within": """MATCH (a:Concept)-[:WITHIN]->(b:Concept) RETURN a.concept_id AS child, b.concept_id AS parent""",
    "cats": """MATCH (n:Notice)-[:IN_SUPPORT_CATEGORY]->(x:SupportCategory) RETURN n.notice_id AS notice_id, x.name AS cat""",
    "about": """MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept)
                RETURN DISTINCT n.notice_id AS notice_id, k.concept_id AS concept_id""",
}


# 공고 질의 답변 근거용 공고 조건(agent/rag/graph_facts.py, 2026-12-14). 조건의 정형 값·출처·검수 여부와
# 개념 이름(지역은 전체 이름), 개념 정의가 인용한 법령 조항을 함께 읽는다. 판정은 하지 않는다.
Q_NOTICE_FACTS = f"""MATCH (n:Notice)-[:HAS_REQUIREMENT]->(q:Requirement)-[:HAS_CONDITION]->(c:Condition)
                     WHERE n.notice_id IN $ids AND c.attribute IN $attrs
                     OPTIONAL MATCH (c)-[:ABOUT]->(k:Concept)
                     OPTIONAL MATCH (k)-[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)
                     OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle|LawAppendix)-[:PART_OF]->(l:ExternalLaw)
                     WITH n, q, c, k, k2, d, l, {PROVISION}
                     RETURN n.notice_id AS notice_id, q.kind AS req_kind, c.cond_id AS cond_id, c.attribute AS attribute,
                            c.operator AS operator, c.value AS value, c.negate AS negate, c.strength AS strength,
                            c.evidence_source AS evidence_source, c.reviewed AS reviewed,
                            collect(DISTINCT coalesce(k.full_name, k.name)) AS concepts,
                            collect(DISTINCT CASE WHEN d IS NULL THEN null ELSE {{term: d.term, defined_concept: k2.name,
                                law_name: l.name, law_url: l.source_url, article_no: article_no, article_title: article_title}} END) AS basis
                     ORDER BY notice_id, attribute, cond_id"""


class GraphUnavailable(RuntimeError):
    pass


class Neo4jGraphRepository:
    """동기 드라이버. FastAPI·에이전트에서는 asyncio.to_thread로 부른다."""

    def __init__(self, uri: str, user: str, password: str, database: str | None = None, timeout_s: float = 10.0):
        try:
            import truststore  # Windows·사내망 인증서 저장소(없으면 기본 번들)

            truststore.inject_into_ssl()
        except ImportError:
            pass
        from neo4j import GraphDatabase

        self._driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=timeout_s,
                                            max_transaction_retry_time=timeout_s)
        self._db = database or None

    def __repr__(self) -> str:  # 주소·계정을 남기지 않는다
        return "Neo4jGraphRepository()"

    def close(self) -> None:
        self._driver.close()

    def _read(self, query: str, **params) -> list[dict]:
        from neo4j import READ_ACCESS
        from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired

        try:
            with self._driver.session(database=self._db, default_access_mode=READ_ACCESS) as s:
                return s.run(query, **params).data()
        except (ServiceUnavailable, SessionExpired, Neo4jError, OSError) as e:
            raise GraphUnavailable(type(e).__name__) from e

    def read_cypher(self, query: str, params: dict | None = None, timeout_s: float = 10.0, max_rows: int = 50) -> list[dict]:
        """모델이 만든 조회 쿼리 실행(text2cypher 대비책). 호출 전에 agent.rag.text2cypher.validate_cypher를 통과해야 한다.
        READ_ACCESS는 라우팅 모드이며 쓰기 차단은 검증기·DB 권한에 의존한다. 서버 쪽 시간 제한(timeout_s)으로 무거운 읽기를 끊는다. 행은 max_rows까지만 읽는다."""
        from itertools import islice

        from neo4j import READ_ACCESS, Query
        from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired

        try:
            with self._driver.session(database=self._db, default_access_mode=READ_ACCESS) as s:
                return [r.data() for r in islice(s.run(Query(query, timeout=timeout_s), params or {}), max_rows)]
        except (ServiceUnavailable, SessionExpired, Neo4jError, OSError) as e:
            raise GraphUnavailable(type(e).__name__) from e

    # ---------- 조회 ----------
    def ping(self) -> bool:
        try:
            return self._read("RETURN 1 AS ok")[0]["ok"] == 1
        except GraphUnavailable:
            return False

    def regions(self) -> list[dict]:
        return self._read(Q_REGIONS)

    def region_paths(self, user_region: str, targets: list[str]) -> dict[str, dict]:
        """조건 지역별 가장 짧은 경로. 없으면 그 지역은 빠진다(→ 평가기 판정이 UNSATISFIED·UNKNOWN)."""
        if not user_region or not targets:
            return {}
        out: dict[str, dict] = {}
        for r in self._read(Q_PATHS, u=user_region, targets=list(set(targets))):
            out.setdefault(r["target"], {"nodes": r["nodes"], "rels": r["rels"],
                                          "edge_evidence": r.get("edge_evidence") or [],
                                          "hops": len(r["rels"])})
        return out

    def region_candidates(self, user_region: str | None) -> dict[str, set[str]]:
        """지역 조건만 본 후보. sat=경로로 충족, unk=사용자가 상위 지역만 입력, nationwide=전국 대상. 질의 한 번."""
        out: dict[str, set[str]] = {"sat": set(), "unk": set(), "nationwide": set()}
        for r in self._read(Q_CANDIDATES, u=user_region, today=_today()):
            out[r["kind"]].add(r["id"])
        out["unk"] -= out["sat"]
        return out

    def region_candidates_split(self, user_region: str | None) -> dict[str, set[str]]:
        """예전 방식(질의 3번). 측정·회귀 비교용으로만 남긴다(tools/measure_service_latency.py)."""
        nation = {r["id"] for r in self._read(Q_NATIONWIDE, today=_today())}
        if not user_region:
            return {"sat": set(), "unk": set(), "nationwide": nation}
        sat = {r["id"] for r in self._read(Q_SAT, u=user_region, today=_today())}
        unk = {r["id"] for r in self._read(Q_UNK, u=user_region, today=_today())} - sat
        return {"sat": sat, "unk": unk, "nationwide": nation}

    def condition_paths(self, user_region: str | None, cond_ids: list[str]) -> list[dict]:
        """지역 조건별 경로(trace_path). nodes가 None이면 사용자 지역에서 닿지 않는다(CHAIN_BROKEN 아님, 지역 불일치·미확인)."""
        if not user_region or not cond_ids:
            return []
        return self._read(Q_COND_PATHS, u=user_region, cids=list(set(cond_ids)))

    def definitions_for_notices(self, notice_ids: list[str]) -> list[dict]:
        """후보 공고의 조건이 가리키는 개념 → 정의 → 조문 → 법령(fetch_definition)."""
        if not notice_ids:
            return []
        return self._read(Q_NOTICE_DEFS, ids=list(set(notice_ids)))

    def evidence(self, notice_ids: list[str], user_region: str | None = None) -> list[dict]:
        """공고들의 조건·개념별 판정 근거 카드(질의 한 번). nodes는 지역 조건에서만 채워지고 None이면 사용자 지역에서
        닿지 않는다. basis는 정의 → 조문·별표 목록이다(법령이 끊기면 law_name이 None)."""
        if not notice_ids:
            return []
        return self._read(Q_EVIDENCE, ids=list(set(notice_ids)), u=user_region)

    def definitions(self, concept_ids: list[str]) -> list[dict]:
        if not concept_ids:
            return []
        return self._read(Q_DEFS, ids=list(set(concept_ids)))

    def notice_facts(self, notice_ids: list[str], attributes: list[str]) -> list[dict]:
        """공고들의 신청 조건(정형 값·출처·검수 여부·개념·정의 법령). 공고 질의 답변의 그래프 근거로 쓴다."""
        if not notice_ids or not attributes:
            return []
        return self._read(Q_NOTICE_FACTS, ids=list(dict.fromkeys(notice_ids)), attrs=list(attributes))

    def boost_rows(self) -> dict[str, list[dict]]:
        """검색 그래프 신호 색인 재료(개념·지역 계층·공고 분야·공고 개념). 읽기 전용 질의 4번."""
        return {name: self._read(query) for name, query in Q_BOOST.items()}

    def notice_subgraph(self, notice_id: str, user_region: str | None = None) -> dict:
        """그래프 화면용 노드·간선. 공고가 없으면 nodes가 빈 목록이다."""
        rows = self._read(Q_NOTICE, nid=notice_id)
        nodes: dict[str, dict] = {}
        edges: list[dict] = []
        edge_buckets: dict[tuple[str, str, str], list[dict]] = {}

        def node(nid: str, kind: str, label: str, **extra) -> None:
            nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, **extra})

        def edge(a: str, b: str, kind: str, **extra) -> None:
            e = {"from": a, "to": b, "type": kind, **extra}
            bucket = edge_buckets.setdefault((a, b, kind), [])
            if e not in bucket:
                bucket.append(e)
                edges.append(e)

        if not rows or rows[0]["notice"] is None:
            return {"notice_id": notice_id, "nodes": [], "edges": []}
        n = rows[0]["notice"]
        node(n["notice_id"], "Notice", n.get("title") or n["notice_id"], detail_url=n.get("detail_url"), fetched_at=n.get("fetched_at"))
        region_targets, concept_ids = [], []
        for r in rows:
            q, c, k = r["req"], r["cond"], r["concept"]
            if not q or not c:
                continue
            node(q["req_id"], "Requirement", f"요건 {q['req_id'].split('#')[-1]} ({q.get('logic')})", logic=q.get("logic"),
                 logic_basis=q.get("logic_basis"))
            edge(n["notice_id"], q["req_id"], "HAS_REQUIREMENT")
            node(c["cond_id"], "Condition", f"{c['attribute']} {c.get('operator') or ''}".strip(), attribute=c["attribute"],
                 operator=c.get("operator"), value=_json(c.get("value")), reviewed=c.get("reviewed"))
            edge(q["req_id"], c["cond_id"], "HAS_CONDITION")
            if k:
                node(k["concept_id"], "Concept", k.get("name") or k["concept_id"], scheme=k.get("scheme"))
                edge(c["cond_id"], k["concept_id"], "ABOUT")
                concept_ids.append(k["concept_id"])
                if c["attribute"] == "region":
                    region_targets.append(k["concept_id"])
        if user_region:
            paths = self.region_paths(user_region, region_targets)
            for target, p in paths.items():
                for i, (a, b, rel) in enumerate(zip(p["nodes"], p["nodes"][1:], p["rels"])):
                    node(a["id"], "Concept", a["name"], scheme="region")
                    node(b["id"], "Concept", b["name"], scheme="region")
                    edge_evidence = p.get("edge_evidence", [])
                    props = edge_evidence[i] if i < len(edge_evidence) else {}
                    edge(a["id"], b["id"], rel, highlight=True,
                         **{k: props[k] for k in ("evidence", "source", "source_field", "basis", "article_ref")
                            if props.get(k) is not None})
                if p["nodes"]:
                    nodes[p["nodes"][0]["id"]]["user"] = True
            for t in region_targets:
                if t not in paths:
                    nodes[t]["broken"] = True  # 사용자 지역에서 닿지 않음(점선)
        for d in self.definitions(concept_ids):
            node(d["def_id"], "Definition", d.get("term") or d["def_id"], needs_review=d.get("needs_review"))
            if d["defined_concept"] != d["concept"]:
                node(d["defined_concept"], "Concept", d.get("defined_name") or d["defined_concept"])
                edge(d["concept"], d["defined_concept"], "IS_A")
            edge(d["defined_concept"], d["def_id"], "DEFINED_BY")
            if d.get("article_id"):
                node(d["article_id"], d.get("provision_kind") or "LawArticle", f"{d.get('article_no')} {d.get('article_title') or ''}".strip(),
                     article_no=d.get("article_no"), article_title=d.get("article_title"))
                node(d["law_id"], "ExternalLaw", d.get("law_name") or d["law_id"], source_url=d.get("law_url"))
                edge(d["def_id"], d["article_id"], "CITES_LAW")
                edge(d["article_id"], d["law_id"], "PART_OF")
        return {"notice_id": notice_id, "nodes": list(nodes.values()), "edges": edges}


def _json(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def from_settings(settings) -> Neo4jGraphRepository | None:
    """Neo4j 설정이 없으면 None(그래프 근거 없이 규칙 판정만)."""
    if not (settings.neo4j_uri and settings.neo4j_user and settings.neo4j_password):
        return None
    if "://" not in settings.neo4j_uri:
        log.warning("NEO4J_URI에 '://'가 없어 그래프 저장소를 쓰지 않는다")
        return None
    return Neo4jGraphRepository(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password.get_secret_value(),
                                settings.neo4j_database)
