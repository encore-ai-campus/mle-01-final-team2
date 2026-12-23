// 검수 후보 → 조건 한 줄(빠른 확인, 2026-12-18). tools/auto_review.py의 auto_conditions()와 같은 방식으로 옮긴다.
// - 속성 묶음(FIELD_GROUP) → 검수 양식 속성(GOLD_FIELD). 유형(TYPE)은 모델이 APPLICANT_TYPE이라 한 것만 신청자 유형, 나머지는 기업 유형
// - 숫자 속성은 값 하나(범위 안)만, 단위는 속성이 정한다(업력·나이 YEAR, 근로자 수 PERSON)
// - 표기 속성은 값이 하나면 EQ, 여럿이면 IN
// - 근거 위치는 조건 문구 위치(condition_reference)를 먼저, 없으면 근거 문장 위치(evidence_reference)
// 화면이 보내는 건 위치·속성·연산자·값뿐이고 근거 문장·id는 서버가 원문에서 만든다(api/routers/reviews.py build_conditions).

export type Ref = { start_char: number; end_char: number };
export type AutoReview = { tier: "GREEN" | "YELLOW" | "RED" | "INFO" | string; reasons?: string[]; class?: string; agree?: boolean; policy?: string;
  /** repeat: 같은 조건이 앞에 또 있음(repeat_of가 대표). paired: 같은 자리의 모델 후보로 본다 */
  fold?: string; repeat_of?: string | null; repeats?: number };
export type ReviewCandidate = {
  candidate_id: string;
  extraction_method: string;
  condition_type: string;
  attribute: string | null;
  operator: string | null;
  value: unknown;
  evidence_reference: Ref | null;
  condition_reference?: Ref | null;
  auto_review?: AutoReview | null;
};
export type FieldInfo = { field: string; kind: "number" | "labels" | "text" };
/** 검수 화면의 작성 중 조건(값은 입력칸 글자: 표기 목록은 쉼표로 잇는다) */
export type CandidateDraft = { condition_type: "ELIGIBILITY" | "EXCLUSION"; field: string; operator: string; value: string; start_char: number; end_char: number };

const FIELD_GROUP: Record<string, string> = {
  region: "LOCATION", residence: "ADDRESS", business_age: "BUSINESS_AGE", founder_age: "AGE",
  business_type: "TYPE", company_size: "TYPE", certification: "CERTIFICATION", industry: "INDUSTRY",
  employee_count: "EMPLOYEE_COUNT", revenue: "REVENUE",
  BUSINESS_LOCATION: "LOCATION", APPLICANT_ADDRESS: "ADDRESS", RESIDENCE: "ADDRESS",
  BUSINESS_AGE: "BUSINESS_AGE", REPRESENTATIVE_AGE: "AGE", APPLICANT_AGE: "AGE",
  BUSINESS_TYPE: "TYPE", APPLICANT_TYPE: "TYPE", CERTIFICATION: "CERTIFICATION", INDUSTRY: "INDUSTRY",
  EMPLOYEE_COUNT: "EMPLOYEE_COUNT", REVENUE: "REVENUE",
};
const GOLD_FIELD: Record<string, string> = {
  LOCATION: "BUSINESS_LOCATION", BUSINESS_AGE: "BUSINESS_AGE", AGE: "REPRESENTATIVE_AGE", CERTIFICATION: "CERTIFICATION", EMPLOYEE_COUNT: "EMPLOYEE_COUNT",
};
const NUMERIC = new Set(["BUSINESS_AGE", "AGE", "EMPLOYEE_COUNT"]);
const NUM_RANGE: Record<string, [number, number]> = { BUSINESS_AGE: [0, 100], AGE: [0, 120], EMPLOYEE_COUNT: [0, 1_000_000] };
const NUM_OPS = new Set(["LT", "LTE", "GT", "GTE", "EQ"]);
const SET_OPS = new Set(["IS_A", "EXISTS", "WITHIN", "EQ", "IN"]);

export const TIER_BADGE: Record<string, { label: string; cls: string }> = {
  GREEN: { label: "자동 확인", cls: "ELIGIBLE" },
  YELLOW: { label: "빠른 확인", cls: "NEEDS_CHECK" },
  RED: { label: "사람 검수", cls: "NOT_ELIGIBLE" },
};

export function candidateSpan(c: Pick<ReviewCandidate, "condition_reference" | "evidence_reference">): Ref | null {
  for (const ref of [c.condition_reference, c.evidence_reference]) {
    if (ref && Number.isInteger(ref.start_char) && Number.isInteger(ref.end_char) && 0 <= ref.start_char && ref.start_char < ref.end_char) return ref;
  }
  return null;
}

/** 후보 값 → 값 목록(규칙 dict, 모델 문자열·목록·숫자). auto_review.raw_values와 같다 */
export function rawValues(v: unknown): unknown[] {
  if (v == null) return [];
  if (Array.isArray(v)) return [...v];
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    if (Array.isArray(o.labels)) return [...o.labels];
    if (Array.isArray(o.concepts) && !o.labels) return [...o.concepts];
    for (const k of ["name", "label", "value"]) if (o[k] != null) return [o[k]];
    return [];
  }
  return [v];
}

function num(x: unknown): number | null {
  if (typeof x === "number" && Number.isFinite(x)) return x;
  if (typeof x === "string" && /^\s*\d+(?:\.\d+)?\s*$/.test(x)) return Number(x);
  return null;
}

/** 후보 하나 → 조건 한 줄. 판정에 쓰지 않는 후보(INFO)·위치 없음·값 해석 불가·양식에 없는 속성이면 null */
export function candidateToDraft(c: ReviewCandidate, fields: Record<string, FieldInfo>): CandidateDraft | null {
  if (c.auto_review?.tier === "INFO") return null;
  if (c.condition_type !== "ELIGIBILITY" && c.condition_type !== "EXCLUSION") return null;
  const g = FIELD_GROUP[c.attribute ?? ""];
  const field = g === "TYPE" ? (c.attribute === "APPLICANT_TYPE" ? "APPLICANT_TYPE" : "BUSINESS_TYPE") : g ? GOLD_FIELD[g] : undefined;
  const info = field ? fields[field] : undefined;
  const ref = candidateSpan(c);
  if (!field || !info || !ref) return null;
  const vals = rawValues(c.value);
  const base = { condition_type: c.condition_type, field, start_char: ref.start_char, end_char: ref.end_char } as const;
  if (NUMERIC.has(g)) {
    if (vals.length !== 1 || info.kind !== "number") return null;
    const n = num(vals[0]);
    const [lo, hi] = NUM_RANGE[g];
    // 숫자 하나짜리 IN·IS_A 등은 '같음'으로 본다(auto_review.canon_op)
    const op = SET_OPS.has(c.operator ?? "") ? "EQ" : c.operator ?? "";
    if (n == null || n < lo || n > hi || !NUM_OPS.has(op)) return null;
    return { ...base, operator: op, value: String(n) };
  }
  if (info.kind !== "labels" || !SET_OPS.has(c.operator ?? "")) return null;
  if (!vals.every((x) => typeof x === "string" && x.trim())) return null;
  const labels = [...new Set((vals as string[]).map((x) => x.trim()))];
  if (!labels.length) return null;
  return { ...base, operator: labels.length === 1 ? "EQ" : "IN", value: labels.join(", ") };
}

export type CandidateGroup<T> = { head: T; repeats: T[]; tier: string | undefined };
const STRICT = ["RED", "YELLOW", "GREEN"];

/** 화면에 먼저 보일 후보(되풀이는 대표 아래로)와 접어 둘 후보. 어느 후보도 버리지 않는다. INFO도 사람이 채택하는 조건이 많아 접지 않는다 */
export function groupCandidates<T extends ReviewCandidate>(cands: T[]): { main: CandidateGroup<T>[]; folded: T[] } {
  const main: CandidateGroup<T>[] = [];
  const folded: T[] = [];
  const repeats: T[] = [];
  const byId = new Map<string, CandidateGroup<T>>();
  for (const c of cands) {
    const ar = c.auto_review;
    if (ar?.fold === "repeat") repeats.push(c);
    else if (ar?.fold === "paired") folded.push(c);
    else {
      const g = { head: c, repeats: [] as T[], tier: ar?.tier };
      main.push(g);
      if (!byId.has(c.candidate_id)) byId.set(c.candidate_id, g);
    }
  }
  for (const c of repeats) {
    const g = byId.get(c.auto_review?.repeat_of ?? "");
    if (!g) main.push({ head: c, repeats: [], tier: c.auto_review?.tier }); // 대표를 못 찾으면 그대로 보인다
    else {
      g.repeats.push(c);
      g.tier = STRICT.find((t) => t === g.tier || t === c.auto_review?.tier) ?? g.tier;
    }
  }
  return { main, folded };
}

/** 같은 속성·같은 근거 위치의 조건이 이미 있는가 */
export function hasDraft(drafts: Pick<CandidateDraft, "field" | "start_char" | "end_char">[], d: Pick<CandidateDraft, "field" | "start_char" | "end_char">): boolean {
  return drafts.some((x) => x.field === d.field && x.start_char === d.start_char && x.end_char === d.end_char);
}

/** 자동 확인(GREEN) 9B 후보를 모두 조건으로. 이미 있는 조건·서로 겹치는 조건(같은 속성·위치)은 뺀다 */
export function greenDrafts(cands: ReviewCandidate[], fields: Record<string, FieldInfo>, existing: Pick<CandidateDraft, "field" | "start_char" | "end_char">[] = []): CandidateDraft[] {
  const out: CandidateDraft[] = [];
  for (const c of cands) {
    if (c.extraction_method !== "llm" || c.auto_review?.tier !== "GREEN") continue;
    const d = candidateToDraft(c, fields);
    if (d && !hasDraft(existing, d) && !hasDraft(out, d)) out.push(d);
  }
  return out;
}
