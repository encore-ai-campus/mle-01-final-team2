import { describe, expect, it } from "vitest";
import { candidateToDraft, greenDrafts, groupCandidates, type FieldInfo, type ReviewCandidate } from "@/lib/reviewCandidates";

// api/routers/reviews.py FIELDS와 같은 종류
const FIELDS: Record<string, FieldInfo> = Object.fromEntries(
  ([
    ["BUSINESS_AGE", "number"], ["REPRESENTATIVE_AGE", "number"], ["BUSINESS_LOCATION", "labels"], ["BUSINESS_TYPE", "labels"],
    ["CERTIFICATION", "labels"], ["APPLICANT_TYPE", "labels"], ["EMPLOYEE_COUNT", "number"], ["OTHER", "text"],
  ] as const).map(([field, kind]) => [field, { field, kind }]),
);
const ref = (s: number, e: number) => ({ start_char: s, end_char: e });
const cand = (p: Partial<ReviewCandidate>): ReviewCandidate => ({
  candidate_id: "c", extraction_method: "llm", condition_type: "ELIGIBILITY", attribute: null, operator: null, value: null,
  evidence_reference: ref(0, 10), auto_review: { tier: "YELLOW" }, ...p,
});

describe("검수 후보 묶기", () => {
  it("되풀이는 대표 아래로, 모델과 겹친 규칙 후보는 접고, INFO는 보이고, 하나도 버리지 않는다", () => {
    const cs = [
      cand({ candidate_id: "a" }),
      cand({ candidate_id: "b", auto_review: { tier: "RED", fold: "repeat", repeat_of: "a" } }),
      cand({ candidate_id: "c", auto_review: { tier: "INFO" } }),
      cand({ candidate_id: "d", extraction_method: "rule", auto_review: { tier: "YELLOW", fold: "paired" } }),
      cand({ candidate_id: "e", auto_review: { tier: "RED", fold: "repeat", repeat_of: "없음" } }),
      cand({ candidate_id: "f", auto_review: null }),
    ];
    const { main, folded } = groupCandidates(cs);
    expect(main.map((g) => [g.head.candidate_id, g.repeats.map((x) => x.candidate_id), g.tier])).toEqual([["a", ["b"], "RED"], ["c", [], "INFO"], ["f", [], undefined], ["e", [], "RED"]]);
    expect(folded.map((x) => x.candidate_id)).toEqual(["d"]);
  });
});

describe("검수 후보 → 조건(빠른 확인)", () => {
  it("규칙 후보: 지역·업력·대표자 나이·기업 규모를 양식 속성으로, 조건 문구 위치를 먼저", () => {
    expect(candidateToDraft(cand({ extraction_method: "rule", attribute: "region", operator: "WITHIN", value: { label: "시흥시", name: "시흥시" },
      condition_reference: ref(3, 6) }), FIELDS)).toEqual({ condition_type: "ELIGIBILITY", field: "BUSINESS_LOCATION", operator: "EQ", value: "시흥시", start_char: 3, end_char: 6 });
    expect(candidateToDraft(cand({ extraction_method: "rule", attribute: "business_age", operator: "LTE", value: { value: 3, unit: "YEAR" } }), FIELDS))
      .toMatchObject({ field: "BUSINESS_AGE", operator: "LTE", value: "3", start_char: 0, end_char: 10 });
    expect(candidateToDraft(cand({ extraction_method: "rule", attribute: "founder_age", operator: "LT", value: { value: 40, unit: "AGE" } }), FIELDS))
      .toMatchObject({ field: "REPRESENTATIVE_AGE", operator: "LT", value: "40" });
    expect(candidateToDraft(cand({ extraction_method: "rule", attribute: "company_size", operator: "IS_A", value: { label: "중소기업" } }), FIELDS))
      .toMatchObject({ field: "BUSINESS_TYPE", operator: "EQ", value: "중소기업" });
    expect(candidateToDraft(cand({ extraction_method: "rule", attribute: "employee_count", operator: "GTE", value: { value: 5, unit: "PERSON" } }), FIELDS))
      .toMatchObject({ field: "EMPLOYEE_COUNT", operator: "GTE", value: "5" });
  });

  it("9B 후보: 목록은 IN(중복 제거), 값 하나는 EQ, 신청자 유형은 APPLICANT_TYPE, 숫자 문자열", () => {
    expect(candidateToDraft(cand({ attribute: "BUSINESS_LOCATION", operator: "IN", value: ["서울특별시", "경기도", "서울특별시"] }), FIELDS))
      .toMatchObject({ field: "BUSINESS_LOCATION", operator: "IN", value: "서울특별시, 경기도" });
    expect(candidateToDraft(cand({ attribute: "BUSINESS_LOCATION", operator: "IN", value: ["대구광역시"] }), FIELDS)).toMatchObject({ operator: "EQ", value: "대구광역시" });
    expect(candidateToDraft(cand({ attribute: "APPLICANT_TYPE", operator: "EQ", value: "예비창업자" }), FIELDS)).toMatchObject({ field: "APPLICANT_TYPE", operator: "EQ" });
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "LTE", value: "7" }), FIELDS)).toMatchObject({ field: "BUSINESS_AGE", operator: "LTE", value: "7" });
    expect(candidateToDraft(cand({ attribute: "CERTIFICATION", operator: "EQ", value: "벤처기업", condition_type: "EXCLUSION" }), FIELDS))
      .toMatchObject({ condition_type: "EXCLUSION", field: "CERTIFICATION" });
  });

  it("옮길 수 없는 후보는 null", () => {
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "LTE", value: 3, auto_review: { tier: "INFO" } }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "LTE", value: 3, condition_type: "PREFERENCE" }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "LTE", value: 3, evidence_reference: null }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "BETWEEN", value: 3 }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "LTE", value: 300 }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "BUSINESS_AGE", operator: "LTE", value: [3, 7] }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "INDUSTRY", operator: "EQ", value: "제조업" }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ extraction_method: "rule", attribute: "exclusion", operator: "TEXT_ONLY", value: { text_only: true } }), FIELDS)).toBeNull();
    expect(candidateToDraft(cand({ attribute: "BUSINESS_LOCATION", operator: "NOT_IN", value: ["서울특별시"] }), FIELDS)).toBeNull();
  });

  it("자동 확인 모두 받아들이기: GREEN 9B 후보만, 같은 속성·위치는 한 번", () => {
    const g = { tier: "GREEN" };
    const cands = [
      cand({ candidate_id: "a", attribute: "BUSINESS_AGE", operator: "LTE", value: 3, evidence_reference: ref(5, 12), auto_review: g }),
      cand({ candidate_id: "b", attribute: "BUSINESS_AGE", operator: "LTE", value: 3, evidence_reference: ref(5, 12), auto_review: g }),
      cand({ candidate_id: "c", extraction_method: "rule", attribute: "business_age", operator: "LTE", value: { value: 3 }, evidence_reference: ref(5, 12), auto_review: g }),
      cand({ candidate_id: "d", attribute: "BUSINESS_LOCATION", operator: "EQ", value: "대구광역시", evidence_reference: ref(0, 5), auto_review: { tier: "YELLOW" } }),
      cand({ candidate_id: "e", attribute: "BUSINESS_LOCATION", operator: "EQ", value: "대구광역시", evidence_reference: ref(0, 5), auto_review: g }),
    ];
    expect(greenDrafts(cands, FIELDS).map((d) => [d.field, d.start_char])).toEqual([["BUSINESS_AGE", 5], ["BUSINESS_LOCATION", 0]]);
    expect(greenDrafts(cands, FIELDS, [{ field: "BUSINESS_LOCATION", start_char: 0, end_char: 5 }]).map((d) => d.field)).toEqual(["BUSINESS_AGE"]);
  });
});
