// 가짜 API 서버(시험용). Next의 중계 코드는 진짜로 돌고, 그 뒤의 FastAPI 자리만 이 서버가 대신한다.
// 응답 모양은 2026-12-27 로컬 FastAPI의 응답에서 옮겼고 내용은 모두 지어냈다. GraphRAG·모델·DB는 시험하지 않는다.
// 상태를 갖지 않는다. 장애는 공고 ID나 질문 글로 고른다(시험끼리 섞이지 않게).
import { createServer } from "node:http";

const PORT = Number(process.env.FAKE_API_PORT ?? 8107);
const NID = "KSTARTUP:E2E001";
const BROKEN_GRAPH = "KSTARTUP:E2E002"; // 그래프 DB가 꺼진 공고
const TITLES = { [NID]: "시험용 창업 도약 지원사업", [BROKEN_GRAPH]: "시험용 판로 개척 지원사업" };
const DISCLAIMER = "이 결과는 참고용입니다. 신청 가능 여부와 선정은 공고 원문과 주관 기관의 판단에 따릅니다.";
const meta = { data_as_of: { KSTARTUP: "2099-01-01T00:00:00+09:00" }, stale: false, versions: { rule: "0.1", data: "e2e", schema: "support-notice-v1", model: null }, disclaimer: DISCLAIMER };
const SEOUL = "REGION:1100000000";
const REGIONS = [
  { id: SEOUL, name: "서울특별시", full_name: "서울특별시", level: "SIDO", parent: "REGION:NATIONWIDE" },
  { id: "REGION:1171000000", name: "송파구", full_name: "서울특별시 송파구", level: "SIGUNGU", parent: SEOUL },
  { id: "REGION:2600000000", name: "부산광역시", full_name: "부산광역시", level: "SIDO", parent: "REGION:NATIONWIDE" },
];

const listItem = (id) => ({
  notice_id: id, source_system: "KSTARTUP", title: TITLES[id], organization: "시험 기관", category: "사업화", deadline: "2099-12-31", is_open: true,
  detail_url: "https://example.com/notice", fetched_at: "2099-01-01", region_label: "서울", region_scope: "SIDO", region_sido_ids: [SEOUL], d_day: 365,
  related_group_id: null, published_at: null, target: "창업 7년 이내 기업", support_amount_max: null,
});
const chunk = (id, key, section, text) => ({ chunk_id: `${id}#${key}:0`, section, origin: "API", text, source_span: null });
const detail = (id) => ({
  ...listItem(id), meta, application_start: "2099-01-01", period_status: "OPEN_WITH_DEADLINE", apply_url: null, contact_text: null,
  attachments: { count: null, text_extracted: 0 }, requirements_status: "parsed", related_count: 0,
  sections: [chunk(id, "eligibility_api", "eligibility_api", "서울 소재 창업 7년 이내 기업이 신청할 수 있습니다."), chunk(id, "support_details", "support_details", "사업화 자금을 최대 3천만원 지원합니다.")],
});

/** 규칙 판정 흉내: 지역은 서울, 업력은 7년 이내 */
function conditions(id, profile = {}) {
  const age = profile.business_age_years;
  const state = (v, ok) => (v == null ? "UNKNOWN" : ok ? "SATISFIED" : "UNSATISFIED");
  const reason = { SATISFIED: "공고 조건에 맞음", UNSATISFIED: "공고 조건과 다름", UNKNOWN: "값 미입력" };
  const row = (key, attribute, field, value, ok, evidence) => {
    const status = state(value, ok);
    return { cond_id: `${id}#C-${key}`, attribute, field, value, status, strength: "hard", reason: reason[status], evidence, path: null, flags: [] };
  };
  return [
    row("region", "region", "region", profile.region, String(profile.region ?? "").startsWith("REGION:11"), "서울 소재"),
    row("business_age", "business_age", "business_age_years", age, age <= 7, "창업 7년 이내"),
  ];
}
function verdictOf(conds) {
  if (conds.some((c) => c.status === "UNSATISFIED")) return "NOT_ELIGIBLE";
  return conds.every((c) => c.status === "SATISFIED") ? "ELIGIBLE" : "NEEDS_CHECK";
}
function eligibility(body) {
  const results = [NID, BROKEN_GRAPH].map((id) => {
    const conds = conditions(id, body.profile);
    return { ...listItem(id), source: "KSTARTUP", requirements: [], verdict: verdictOf(conds), structured: "PASS", reasons: [], conditions: conds, score: null, provisional: false, structure_ok: false,
      basic_met: false, individual_conditions: [], checklist: [], unparsed_text: [], other_region: false, maybe_other_region: null };
  });
  const counts = {};
  for (const r of results) counts[r.verdict] = (counts[r.verdict] ?? 0) + 1;
  return { evaluated: results.length, candidates: results.length, counts, basic_met_count: 0, missing_inputs: [], results, meta, evaluation_id: "ev_e2e", reason_codes: [], relax_hints: [],
    searched: { notices: results.length, source: "ALL", include_closed: false, with_question: !!body.question }, excluded_other_region: 0, region_filter: { user_sido_label: "서울" }, individual_filter: null };
}
function checks(id, body) {
  const conds = conditions(id, body.profile);
  const count = (key) => conds.reduce((o, c) => ({ ...o, [key(c)]: (o[key(c)] ?? 0) + 1 }), {});
  const source = (c) => (c.value == null ? "MISSING" : "INPUT");
  return {
    notice_id: id, evaluation_id: "ev_e2e", meta, by_result: count((c) => c.status), by_source: count(source),
    result: { notice_id: id, verdict: verdictOf(conds), structured: "PASS", reasons: [], basic_met: false, provisional: false, structure_ok: false,
      requirements: [{ req_id: `${id}#R1`, logic: "AND", logic_basis: "explicit", status: "SATISFIED", cond_ids: conds.map((c) => c.cond_id) }] },
    checks: conds.map((c) => ({ cond_id: c.cond_id, attribute: c.attribute, strength: c.strength, required: { label: c.evidence }, my_value: { value: c.value ?? null, source: source(c), field: c.field },
      result: c.status, reason: c.reason, evidence: { text: c.evidence }, path: null, flags: [] })),
  };
}
function graph(id) {
  const node = (i, kind, label, more = {}) => ({ id: i, kind, label, ...more });
  const edge = (from, to, type, more = {}) => ({ from, to, type, ...more });
  return { notice_id: id, nodes: [
    node(id, "Notice", TITLES[id]), node(`${id}#R1`, "Requirement", "요건 R1 (AND)"), node(`${id}#C-region`, "Condition", "region WITHIN", { attribute: "region", operator: "WITHIN" }),
    node(SEOUL, "Concept", "서울특별시"), node("DEF:창업기업", "Definition", "창업기업"), node("LAW:1:A2", "LawArticle", "2 정의", { article_no: "2", article_title: "정의" }), node("LAW:1", "ExternalLaw", "중소기업창업 지원법"),
  ], edges: [
    edge(id, `${id}#R1`, "HAS_REQUIREMENT"), edge(`${id}#R1`, `${id}#C-region`, "HAS_CONDITION"), edge(`${id}#C-region`, SEOUL, "ABOUT", { highlight: true }),
    edge("DEF:창업기업", "LAW:1:A2", "CITES_LAW"), edge("LAW:1:A2", "LAW:1", "PART_OF"),
  ] };
}

const FIELDS = [
  { id: "p1-f01", label: "기업명", kind: "short", required: false },
  { id: "p1-f02", label: "상시근로자수 (명)", kind: "short", required: false },
  { id: "p1-f03", label: "사업 개요", kind: "narrative", required: false },
];
const parsed = (id) => ({ status: "PARSED", required_documents: [], forms: [{ form_id: "UPLOAD:e2e:p1", notice_id: id, name: "지원사업 참여 신청서", file_name: "application-form.docx", document_type: "APPLICATION",
  format: "DOCX", source: "USER_UPLOAD", fields: FIELDS, fields_detected: FIELDS.length, required_docs: [] }] });
const draftField = (f, more) => ({ field_id: f.id, label: f.label, kind: f.kind, required: false, status: "BLANK", text: "", note: "", sources: [], can_example: true, ...more });
const draft = (b) => ({ notice_id: b.notice_id, form_id: "UPLOAD:e2e:p1", form_name: "지원사업 참여 신청서", document_type: "APPLICATION", status: "DRAFT", review: { status: "NOT_RUN", applied: [], rejected: [] },
  counts: { AUTO: 1, EXAMPLE: 0, BLANK: 1, MANUAL: 1 }, checks: [], notice: "참고용 초안입니다.",
  fields: [draftField(FIELDS[0], { status: "MANUAL", can_example: false }), draftField(FIELDS[1], { status: "AUTO", text: "5명" }), draftField(FIELDS[2])] });

const sse = (o) => `data: ${JSON.stringify(o)}\n\n`;
const agent = (status, more = {}) => ({ type: "agent", name: "notice_qa", status, step: 1, requested_agent: "notice_qa", runner: "notice_qa", fallback: false, fallback_reason: null, graph_query_executed: false, ...more });
async function chat(body, res) {
  const id = body.notice_id ?? NID;
  const c = { ...chunk(id, "support_details", "support_details", "사업화 자금을 최대 3천만원 지원합니다."), notice_id: id, title: TITLES[id], source: "KSTARTUP", detail_url: "https://example.com/notice", fetched_at: "2099-01-01", score: 0.0164 };
  const token = (text) => sse({ type: "token", agent: "notice_qa", source: "model", text });
  res.writeHead(200, { "content-type": "text/event-stream; charset=utf-8" });
  res.write(sse({ type: "route", plan: ["notice_qa"], method: "rule", intent: "NOTICE_QA", reason: "지목한 공고의 내용을 묻는 질문" }));
  res.write(sse(agent("start")));
  res.write(sse({ type: "retrieval", agent: "notice_qa", query: body.question, rewritten: false, mode: "hybrid", scope: 1, chunks: [c] }));
  // 우리 모델이 답하지 못한 경우. 켠 값을 그대로 돌려준다
  if (String(body.question).includes("모델 장애")) return void res.end(sse({ type: "done", outcome: "degraded", reason_code: "SERVICE_DEGRADED", tools_used: [], agents: ["notice_qa"], plan: ["notice_qa"], runs: [], own_model_only: body.own_model_only === true }));
  res.write(token("사업화 자금을 최대 3천만원 "));
  await new Promise((r) => setTimeout(r, 200)); // 글이 나뉘어 와도 이어 붙는지
  if (String(body.question).includes("끊김")) return void res.destroy(); // 답변 도중 서버가 끊긴다
  res.write(token(`지원합니다. [${c.chunk_id}]`));
  res.write(sse({ type: "citation", agent: "notice_qa", chunk_ids: [c.chunk_id], actual_chunk_ids: [c.chunk_id], supplemental_chunk_ids: [] }));
  res.write(sse(agent("end", { outcome: "answered", reason_code: null })));
  res.end(sse({ type: "done", outcome: "answered", reason_code: null, tools_used: [], agents: ["notice_qa"], plan: ["notice_qa"], route_method: "rule", intent: "NOTICE_QA", provider: "fake_model", runs: [], disclaimer: DISCLAIMER }));
}

const fail = (code, message) => ({ detail: { error: { code, message } } });
const readBody = async (req) => {
  const parts = [];
  for await (const p of req) parts.push(p);
  return Buffer.concat(parts);
};
const asJson = (buf) => JSON.parse(buf.toString("utf-8") || "{}");

createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);
  const path = decodeURIComponent(url.pathname);
  const send = (body, status = 200) => {
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify(body));
  };
  try {
    const raw = await readBody(req);
    const id = Object.keys(TITLES).find((t) => path.includes(t));
    if (path === "/health") return send({ status: "ok", fake: true });
    if (path === "/api/auth/config") return send({ enabled: false, url: null, publishable_key: null, providers: [] });
    if (path === "/api/me") return send({ user_id: "local-dev", role: "user", dev: true, email: null });
    if (path === "/api/meta") return send(meta);
    if (path === "/api/concepts") return send({ scheme: "region", source: "neo4j", items: REGIONS });
    if (path === "/api/notices") return send({ items: Object.keys(TITLES).map(listItem), page: 1, size: 20, total: 2, excluded_other_region: 0, meta });
    if (id && path === `/api/notices/${id}`) return send(detail(id));
    if (id && path === `/api/notices/${id}/related`) return send({ notice_id: id, items: [], total: 0, meta });
    if (id && path === `/api/notices/${id}/forms`) return send({ notice_id: id, action: "FORM_CHECK_NEEDED", required_documents: [], forms: [], sign_yourself: [] });
    if (path === "/api/eligibility") {
      const body = asJson(raw);
      return body.question === "장애" ? send(fail("SERVICE_DEGRADED", "잠시 뒤 다시 시도해 주세요."), 503) : send(eligibility(body));
    }
    if (path === "/api/eligibility/next-question") {
      const { region, business_age_years: age, pre_founder: pre } = asJson(raw).profile;
      return send({ question: !region ? { field: "region", notices: 2, fewer: null } : age == null && !pre ? { field: "stage", notices: 2, fewer: 2 } : null });
    }
    if (id && path === `/api/eligibility/${id}`) return send(checks(id, asJson(raw)));
    if (path === "/api/graph/path") {
      const nid = url.searchParams.get("notice_id");
      return nid === BROKEN_GRAPH ? send(fail("SERVICE_DEGRADED", "그래프 DB에 닿지 않습니다."), 503) : send(graph(nid));
    }
    if (path === "/api/chat") return await chat(asJson(raw), res);
    if (path === "/api/applications/forms/parse") return send(parsed(url.searchParams.get("notice_id")));
    if (path === "/api/applications/draft") return send(draft(asJson(raw)));
    if (path === "/api/applications/draft/fill-preview") return send({ fillable: FIELDS.map((f) => f.id), skipped: [], rebuilt: true, groups: {}, extra_fields: [], tickable: [], tables: {} });
    if (path === "/api/applications/draft/export") {
      // 웹이 보낸 값이 몇 칸인지 그대로 돌려줘 값이 전달됐는지 볼 수 있게 한다
      const values = asJson(raw.subarray(0, Number(req.headers["x-json-length"]))).values ?? {};
      res.writeHead(200, { "content-type": "application/octet-stream", "content-disposition": `attachment; filename="draft.hwpx"; filename*=UTF-8''${encodeURIComponent("신청서_초안.hwpx")}`,
        "x-fill-report": encodeURIComponent(JSON.stringify({ filled: Object.keys(values).length, rebuilt: true, skipped: [] })) });
      return void res.end(Buffer.from("PK\u0003\u0004fake"));
    }
    if (path.startsWith("/api/admin") || path.startsWith("/health/")) return send(fail("ROLE_DENIED", "관리자만 쓸 수 있습니다."), 403);
    return send(fail("NOT_FOUND", `가짜 API에 없는 주소: ${path}`), 404);
  } catch (e) {
    if (!res.headersSent) send(fail("FAKE_API_ERROR", String(e)), 500);
    else res.destroy();
  }
}).listen(PORT, () => console.log(`fake api ${PORT}`));
