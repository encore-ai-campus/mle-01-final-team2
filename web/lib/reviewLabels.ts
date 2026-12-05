// 후보를 사람 말로(2026-12-05 운영 시험: 'business_age LT {"unit":"YEAR","value":1}'처럼 보이던 문제). 원래 값은 마우스를 올리면 보인다
const CAND_ATTR: Record<string, string> = {
  business_age: "업력", founder_age: "대표자 나이", region: "사업장 소재지", company_size: "기업 규모", certification: "인증·확인서",
  business_type: "기업·신청자 유형", applicant_type: "신청 대상", employee_count: "상시 근로자 수", revenue: "매출액", industry: "업종",
};
const CAND_OP: Record<string, string> = {
  LT: "미만", LTE: "이하", GT: "초과", GTE: "이상", EQ: "", IN: "중 하나", NOT_IN: "제외", IS_A: "해당", WITHIN: "안",
  BETWEEN: "사이", EXISTS: "있음", NOT_EXISTS: "없음",
};
const UNIT_TEXT: Record<string, string> = { YEAR: "년", MONTH: "개월", DAY: "일", AGE: "세", PERSON: "명", KRW: "원", WON: "원", PERCENT: "%" };
function candValue(v: unknown, unit?: string | null): string {
  const u = (x: unknown) => (typeof x === "string" ? (UNIT_TEXT[x] ?? x) : "");
  if (v == null) return "";
  if (Array.isArray(v)) return v.map((x) => candValue(x)).join(", ");
  if (typeof v !== "object") return `${v}${u(unit)}`;
  const o = v as Record<string, unknown>;
  const un = o.unit ?? unit;
  if (o.min != null || o.max != null) return `${o.min ?? ""}~${o.max ?? ""}${u(un)}`;
  if (o.value != null) return `${candValue(o.value)}${u(un)}`;
  for (const k of ["label", "labels", "name", "names", "values"]) if (o[k] != null) return candValue(o[k]);
  return JSON.stringify(v);
}
export function candidateText(c: { attribute: string | null; operator: string | null; value: unknown; unit?: string | null }): string {
  const attr = c.attribute ? (CAND_ATTR[c.attribute] ?? c.attribute) : "속성 미정";
  const op = c.operator ? (CAND_OP[c.operator] ?? c.operator) : "";
  return [attr, candValue(c.value, c.unit), op].filter(Boolean).join(" ");
}
