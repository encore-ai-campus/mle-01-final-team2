"""Build revised condition candidates from the confirmed C correction requests."""
import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "outputs/v4_condition_integration_20261208"
OUT = ROOT / "outputs/core_c_corrections_20261216"
CONFIRMATION = ROOT / "data/goldsets/core_gold_c_final_confirmation_20261216.json"
PARTIAL_APPROVAL = ROOT / "data/goldsets/core_gold_partial_approval_20261216.json"
SOURCE = ROOT / ("outputs/baseline_recovery_20261208/restored/data/eval/"
                 "new_three_value_review_v2_20261207/input_sections.jsonl")
OFFICIAL = ROOT / "outputs/official_source_comparison_20261209"
ATOM_FILE = "v4_atomic_conditions.jsonl"
LOGIC_FILE = "v4_notice_logic.jsonl"


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def refs(tree):
    if not tree:
        return set()
    if tree["node_type"] == "CONDITION_REF":
        return {tree["condition_id"]}
    return set().union(*(refs(child) for child in tree["children"]))


def group(operator, children, context):
    if len(children) == 1 and operator in {"AND", "OR"}:
        return copy.deepcopy(children[0])
    key = json.dumps([operator, context, children], sort_keys=True).encode()
    return {"node_type": "LOGICAL_GROUP", "operator": operator, "children": copy.deepcopy(children),
            "group_id": "V4L:" + hashlib.sha256(key).hexdigest()[:24].upper(),
            "review_status": "UNREVIEWED", "evidence": None}


def roots(notice):
    yield notice, "application_root"
    yield notice, "integrated_track_union_root"
    for track in notice["track_roots"]:
        yield notice["track_roots"], track
    for entries in notice["sections"].values():
        for entry in entries:
            yield entry, "root"


def replace(notice, target, replacement, *, application_only=False):
    def rewrite(node):
        if not node or refs(node).isdisjoint(target):
            return node
        if refs(node) == target:
            return copy.deepcopy(replacement)
        if node["node_type"] == "CONDITION_REF":
            raise ValueError("Partial rewrite of a split condition set")
        children = [result for child in node["children"] if (result := rewrite(child))]
        if not children:
            return None
        if children == node["children"]:
            return node
        return group(node["operator"], children, node["group_id"])

    locations = [(notice, "application_root")] if application_only else list(roots(notice))
    for obj, key in locations:
        obj[key] = rewrite(obj[key])


def main():
    from tools.graphrag.v4_notice_runner import preflight

    confirmation = json.loads(CONFIRMATION.read_text(encoding="utf-8"))
    approved_scope = json.loads(PARTIAL_APPROVAL.read_text(encoding="utf-8"))
    corrections = {row["target_id"] for row in confirmation["review_outcomes"]
                   if row["C_final_decision"] == "CORRECTION_REQUESTED"}
    held = {row["target_id"] for row in approved_scope["items"]
            if row["proposed_status"] == "HOLD_CORRECTION" and not row["engine_input_authorized"]}
    assert len(corrections) == 18 and corrections == held
    for artifact in confirmation["source_artifacts"].values():
        path = ROOT / artifact["path"]
        assert digest(path) == artifact["sha256"], path

    atoms = {row["condition_id"]: row for row in read(BASE / ATOM_FILE)}
    notices = {row["notice_label"]: row for row in read(BASE / LOGIC_FILE)}
    before = {label: preflight(row, atoms)["problems"] for label, row in notices.items()}
    sources = {row["청크 ID"]: row["수집된 원문 그대로"] for row in read(SOURCE)}
    inventory = {row["document_id"]: row for row in read(OFFICIAL / "source_inventory.jsonl")}
    evidence_paths = set()

    def section(label, identifier):
        return next(entry for entries in notices[label]["sections"].values() for entry in entries
                    if entry["section_id"] == identifier)

    def atom(identifier):
        ids = refs(section(identifier[:3], identifier)["root"])
        only, = ids
        return atoms[only]

    def move(label, identifier, domain):
        entry = section(label, identifier)
        sections = notices[label]["sections"]
        sections[entry["domain"]].remove(entry)
        entry["domain"] = domain
        sections.setdefault(domain, []).append(entry)
        for cid in refs(entry["root"]):
            row = atoms[cid]
            row["domain"] = domain
            row["condition_role"] = {
                "COMMON_EXCLUSION": "EXCLUSION",
                "PAYMENT": "PROCEDURAL",
                "PROCEDURES": "PROCEDURAL",
            }[domain]

    def cite(row, quote):
        old = row["evidence"][0]
        source = sources[old["chunk_id"]]
        assert source.count(quote) == 1
        start = source.index(quote)
        row["evidence"] = [dict(old, start_char=start, end_char=start + len(quote),
                                evidence_quote=quote, text_sha256=hashlib.sha256(source.encode()).hexdigest())]

    def descriptive(row, text):
        row["predicate_text"] = text
        if isinstance(row.get("value"), dict) and "predicate_text" in row["value"]:
            row["value"]["predicate_text"] = text

    def attach(row, document, quote, *, image_region=None):
        record = inventory[document]
        assert record["notice_id"] == row["notice_id"] and record["kind"] == "ATTACHMENT"
        raw = ROOT / record["raw_file"]
        assert digest(raw) == record["raw_sha256"]
        evidence_paths.add(raw)
        reference = {"document_id": document, "raw_sha256": record["raw_sha256"], "quote": quote}
        if image_region:
            reference.update(image_region=image_region, match="VISUAL_TRANSCRIPTION")
        else:
            assert record["acquired"]
            path = OFFICIAL / "text" / f"{document}.json"
            pages = json.loads(path.read_text(encoding="utf-8"))
            assert pages == record["pages"]
            page, = (page for page in pages if page["text"].count(quote) == 1)
            start = page["text"].index(quote)
            reference.update(page=page.get("page"), start_char=start, end_char=start + len(quote),
                             text_sha256=hashlib.sha256(page["text"].encode()).hexdigest())
            evidence_paths.add(path)
        row["context"].setdefault("c_correction_attachment_evidence", []).append(reference)

    def reconcile(label, identifier, replacement):
        replace(notices[label], refs(section(label, identifier)["root"]), replacement)

    sale = atom("N01-C02:COMMON_REQUIRED")
    descriptive(sale, "온라인 판매 가능한 소비재·완제품의 제조·판매·유통 중 하나 이상")
    assert "온라인으로 판매 가능한 소비재·완제품을 제조·판매·유통하는" in sale["evidence"][0]["evidence_quote"]

    n02 = atom("N02-SRC-015:1")
    replace(notices["N02"], {n02["condition_id"]}, None, application_only=True)
    move("N02", "N02-SRC-015:1", "PAYMENT")
    descriptive(n02, "신청일이 보험가입기간에 포함되어도 2025년 이전에 납입완료한 건은 지원 제외")
    attach(n02, "N02_a03bdd86cfbefccd",
           "신청일이 보험가입기간에 포함되어도 2025년 이전에 납입완료한 건은  \n 지원 제외")
    n02["status"] = "REVIEW_CANDIDATE"
    n02["assessment"] = "MANUAL_ASSESSMENT"
    n02["execution_blockers"] = ["DOMAIN_EFFECT_OR_PHASE_REQUIRES_ADAPTER"]
    section("N02", "N02-SRC-015:1")["semantic_relation_status"] = "SOURCE_CONFIRMED_NON_ELIGIBILITY"

    paperwork = atom("N04-SRC-004:1")
    replace(notices["N04"], {paperwork["condition_id"]}, None, application_only=True)
    move("N04", "N04-SRC-004:1", "PROCEDURES")
    history = atom("N04-SRC-003:1")
    replace(notices["N04"], {history["condition_id"]}, None, application_only=True)
    track = "주식가치 평가 자문"
    history["track"] = section("N04", "N04-SRC-003:1")["track"] = track
    paperwork["track"] = section("N04", "N04-SRC-004:1")["track"] = track
    descriptive(paperwork, "주식가치 평가 자문 제출서류. 서류 제출은 신청 절차")
    attach(paperwork, "N04_f0ebccb9fd21d831", "제출서류 : 사업자등록증 사본,",
           image_region="지원대상 및 지원내용 표의 주식가치 평가 자문 열")
    paperwork["status"] = "REVIEW_CANDIDATE"
    paperwork["assessment"] = "MANUAL_ASSESSMENT"
    paperwork["execution_blockers"] = ["DOMAIN_EFFECT_OR_PHASE_REQUIRES_ADAPTER"]
    section("N04", "N04-SRC-004:1")["semantic_relation_status"] = "SOURCE_CONFIRMED_NON_ELIGIBILITY"
    descriptive(history, "최근 3년 내 주식가치평가 지원 이력이 있으면 해당 자문 트랙 제외. 기간 산정 기준 확인 필요")
    attach(history, "N04_f0ebccb9fd21d831", "주식가치 평가는 업체별 1회/3년에 한하여 지원",
           image_region="지원대상 및 지원내용 표 아래 첫 각주")
    history["status"] = "REVIEW_CANDIDATE"
    history["assessment"] = "MANUAL_ASSESSMENT"
    history["execution_blockers"] = ["THREE_YEAR_REFERENCE_AND_SUPPORT_HISTORY_UNCONFIRMED"]
    section("N04", "N04-SRC-003:1")["semantic_relation_status"] = "TRACK_CONFIRMED_REFERENCE_UNRESOLVED"
    n04 = notices["N04"]
    n04["track_roots"][track] = group("UNRESOLVED", [n04["track_roots"][track],
                                                     section("N04", "N04-SRC-003:1")["root"]], track)
    n04["integrated_track_union_root"] = group("OR", list(n04["track_roots"].values()), "N04-track-union")
    n04["application_root"] = copy.deepcopy(n04["integrated_track_union_root"])

    n05_key = "N05-C03:COMMON_EXCLUSION"
    old_ids = refs(section("N05", n05_key)["root"])
    inspection, = (atoms[cid] for cid in old_ids if atoms[cid]["predicate_text"] == "사후관리 목적의 안전성 검사")
    old_id = inspection["condition_id"]
    inspection = copy.deepcopy(inspection)
    quote = "인증서 신규\uf09e갱신\uf09e변경이 아닌 사후관리 목적으로 안전성 검사를 진행한 경우에 대해서는 지원 불가"
    cite(inspection, quote)
    descriptive(inspection, "인증서 신규·갱신·변경이 아닌 사후관리 목적의 안전성 검사를 진행한 경우")
    inspection["condition_id"] = "V4A:" + hashlib.sha256((old_id + quote).encode()).hexdigest()[:24].upper()
    inspection["context"]["replaces_condition_ids"] = sorted(old_ids)
    atoms[inspection["condition_id"]] = inspection
    reconcile("N05", n05_key, {"node_type": "CONDITION_REF", "condition_id": inspection["condition_id"]})
    for cid in old_ids:
        atoms[cid]["active"] = False

    staffing = "N06-C02:COMMON_REQUIRED"
    gap, short, fixed = section("N06", staffing)["root"]["children"]
    gap_atom = atoms[gap["condition_id"]]
    assert gap_atom["condition_id"] == "V4A:DCC10BE0BEA13C8A6400A4EE"
    descriptive(gap_atom, "일시적인 인력 공백")
    cite(gap_atom, "일시적인 인력 공백으로 단기 또는 기간제 채용이 필요한 기업")
    reconcile("N06", staffing, group("AND", [gap, group("OR", [short, fixed], staffing)], staffing))

    industry = atom("N08-SRC-003:1")
    descriptive(industry, "불건전업종, 사치향락업 등 일부 업종 제외 (붙임2 참조)")
    assert industry["predicate_text"] in industry["evidence"][0]["evidence_quote"]
    move("N08", "N08-SRC-003:1", "COMMON_EXCLUSION")
    attach(industry, "N08_6ac3e1a159ef98c4", "【붙임2】\n\n용인시 특례보증 지원 제외 업종")
    industry["status"] = "REVIEW_CANDIDATE"
    industry["assessment"] = "MANUAL_ASSESSMENT"
    industry["execution_blockers"] = ["PROFILE_INDUSTRY_CODE_AND_EXCEPTION_MAPPING_UNCONFIRMED"]
    section("N08", "N08-SRC-003:1")["semantic_relation_status"] = "ATTACHMENT_CONFIRMED_MAPPING_UNRESOLVED"

    sanctions = refs(section("N09", "N09-AUDIT-021:1")["root"])
    replace(notices["N09"], sanctions, None, application_only=True)
    assert refs(notices["N09"]["application_root"]).isdisjoint(sanctions)

    n16 = notices["N16"]
    branches = [section("N16", sid)["root"] for sid in ("N16-C01:COMMON_REQUIRED", "N16-C02:COMMON_REQUIRED")]
    n16["application_root"] = group("OR", branches, "N16-company-or-branch")
    n16["root_relation_status"] = "REVIEW_SPECIFIED_OR_WITH_UNKNOWN_INDUSTRY"
    for cid in refs(n16["application_root"]):
        row = atoms[cid]
        if row["field"] == "INDUSTRY":
            # Opt into the generic profile sector adapter. The adapter only
            # evaluates explicit recognized sector input and keeps missing or
            # ambiguous values UNKNOWN.
            if row.get("assessment") != "MANUAL_ASSESSMENT":
                row["profile_mapping"] = "profile-mapping-v1"
            row.update(operational_condition=None, schema_representable=False, engine_scalar_supported=False)
            row["execution_blockers"] = sorted(set(row["execution_blockers"]) | {"INDUSTRY_MATCH_UNCONFIRMED"})

    # Preserve N18's reviewed applicant-type OR startup-age structure while
    # declaring which existing scalar profile fields can evaluate its leaves.
    for cid in refs(notices["N18"]["application_root"]):
        row = atoms[cid]
        if row.get("assessment") == "MANUAL_ASSESSMENT":
            continue
        if row.get("field") == "APPLICANT_TYPE" and row.get("operator") in {"EQ", "IN"}:
            row["profile_mapping"] = "profile-mapping-v1"
        elif (row.get("field") == "BUSINESS_AGE" and row.get("operator") in {"LT", "LTE", "GT", "GTE", "EQ"}
              and isinstance(row.get("value"), (int, float)) and not isinstance(row.get("value"), bool)):
            row["profile_mapping"] = "profile-mapping-v1"

    foreign = atom("N18-SRC-003:1")
    descriptive(foreign, "한국 시장 진출을 희망하는 외국 스타트업. 외국 스타트업 정의와 예비창업자 적용 범위 확인 필요")
    assert "foreign startup companies wishing to enter the Korean market" in foreign["evidence"][0]["evidence_quote"]
    attach(foreign, "N18_103a3f4df737a76e",
           "Eligibility: Prospective entrepreneurs or startup companies with less than 7 years of business")
    attach(atom("N18-SRC-004:1"), "N18_103a3f4df737a76e",
           "The business operation history shall be determined based on the membership start date.")
    attach(atom("N18-SRC-004:1"), "N18_103a3f4df737a76e",
           "industry startup fields publicly noticed by the Minister of SMEs and Startups can apply up to 10 years")
    attach(atom("N10-SRC-003:1"), "N10_9176fd4d8aafe09f", "「2027년도 중소기업 유공자 포상」 \n신청 요령")
    attach(atom("N20-SRC-003:1"), "N20_83ea42ad60e6b28c", "38) 기후변화 적응기반 기술")

    launch = "N19-C02:TRACK_REQUIRED"
    _, preparation = section("N19", launch)["root"]["children"]
    replace(notices["N19"], refs(preparation), group("OR", preparation["children"], launch))

    for label, row in notices.items():
        assert not row["engine_execution_allowed"] and not row["whole_notice_completeness_confirmed"]
        for obj, key in roots(row):
            assert all(atoms[cid]["notice_id"] == row["notice_id"] and atoms[cid]["active"]
                       for cid in refs(obj[key]))
        new_errors = [issue for issue in preflight(row, atoms)["problems"] if issue not in before[label]]
        assert not new_errors, (label, new_errors)
    for row in atoms.values():
        assert not row["engine_execution_allowed"]
        for ev in row["evidence"]:
            source = sources[ev["chunk_id"]]
            assert source[ev["start_char"]:ev["end_char"]] == ev["evidence_quote"]
            assert hashlib.sha256(source.encode()).hexdigest() == ev["text_sha256"]

    OUT.mkdir(parents=True, exist_ok=True)
    for filename, rows in ((ATOM_FILE, atoms.values()), (LOGIC_FILE, notices.values())):
        (OUT / filename).write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                                    encoding="utf-8", newline="\n")
    paths = [BASE / ATOM_FILE, BASE / LOGIC_FILE, SOURCE, CONFIRMATION, PARTIAL_APPROVAL,
             OFFICIAL / "source_inventory.jsonl", *sorted(evidence_paths), OUT / ATOM_FILE, OUT / LOGIC_FILE]
    (OUT / "candidate_manifest.json").write_text(
        json.dumps({path.relative_to(ROOT).as_posix(): digest(path) for path in paths}, indent=2) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
