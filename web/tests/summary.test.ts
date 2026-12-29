import { describe, expect, it } from "vitest";

import { noticeSummary, type SummaryEvidence } from "@/lib/summary";

const section = (chunk_id: string, section: string, origin: string, text: string): SummaryEvidence => ({ chunk_id, section, origin, text });

describe("noticeSummary", () => {
  it("정액·최대액·총사업비와 기업별 한도를 숫자 비교 없이 원문 그대로 보존한다", () => {
    const summary = noticeSummary([
      section("k1", "support_details", "API", "정액 사업화 자금 1,000만원을 지원합니다."),
      section("b1", "att_benefit@f0-12", "ATTACHMENT", "총사업비는 10억원이며 기업별 지원 한도는 최대 2천만원입니다."),
    ], { count: 1, text_extracted: 1 });
    expect(summary.amountField.evidence.map((x) => x.text)).toEqual([
      "정액 사업화 자금 1,000만원을 지원합니다.",
      "총사업비는 10억원이며 기업별 지원 한도는 최대 2천만원입니다.",
    ]);
    expect(summary.amountField.evidence[1]).toMatchObject({ chunk_id: "b1", section: "att_benefit@f0-12", origin: "ATTACHMENT" });
  });

  it("융자·비금전 지원과 자부담·지원율 표현을 별도로 남긴다", () => {
    const summary = noticeSummary([
      section("s1", "support_details", "API", "융자 및 사업화 멘토링을 제공합니다."),
      section("s2", "att_benefit@f0-20", "ATTACHMENT", "기업은 총사업비의 20%를 자부담합니다."),
      section("s3", "att_benefit@f0-21", "ATTACHMENT", "지원율은 총사업비의 80%입니다."),
    ], { count: 2, text_extracted: 2 });
    expect(summary.support.evidence[0].text).toContain("융자 및 사업화 멘토링");
    expect(summary.support.evidence[0].supportKind).toBe("non_cash");
    expect(summary.selfPayField.evidence.map((x) => x.text)).toEqual([
      "기업은 총사업비의 20%를 자부담합니다.",
      "지원율은 총사업비의 80%입니다.",
    ]);
  });

  it("첨부에만 있는 대상·신청 방법의 chunk와 출처를 유지한다", () => {
    const summary = noticeSummary([
      section("e1", "att_eligibility@f0-100", "ATTACHMENT", "서울 소재 창업기업이며 다음 조건을 모두 충족해야 합니다."),
      section("e2", "att_exclusion@f0-220", "ATTACHMENT_OCR", "금융기관 채무불이행 기업은 신청할 수 없습니다."),
      section("m1", "att_method@f0-340", "ATTACHMENT", "온라인 접수 후 신청서를 제출합니다."),
    ], { count: 3, text_extracted: 3 });
    expect(summary.eligibility.evidence.map((x) => x.text)).toEqual([
      "서울 소재 창업기업이며 다음 조건을 모두 충족해야 합니다.",
      "금융기관 채무불이행 기업은 신청할 수 없습니다.",
    ]);
    expect(summary.eligibility.evidence.map((x) => x.chunk_id)).toEqual(["e1", "e2"]);
    expect(summary.applicationMethod.evidence[0]).toMatchObject({ chunk_id: "m1", origin: "ATTACHMENT" });
  });

  it("일부 AND/OR/제외 조건을 줄이거나 반대로 합성하지 않는다", () => {
    const clause = "A 또는 B 업종 중 하나에 해당하고, 최근 2년 내 지원사업 제재를 받은 기업은 제외합니다.";
    const summary = noticeSummary([section("logic1", "eligibility_api", "API", clause)], { count: 0, text_extracted: 0 });
    expect(summary.eligibility.evidence[0].text).toBe(clause);
  });

  it("지원금 미기재와 첨부 추출 실패를 구분하고 금액을 만들어내지 않는다", () => {
    const missing = noticeSummary([section("b1", "support_details", "API", "전문가 멘토링과 판로 상담을 제공합니다.")], { count: 2, text_extracted: 1 });
    expect(missing.amountField.status).toBe("attachment_unavailable");
    expect(missing.attachmentNote).toContain("1/2건");
    expect(missing.support.evidence[0].text).toContain("멘토링");

    const complete = noticeSummary([section("b2", "support_details", "API", "전문가 멘토링만 제공합니다.")], { count: 0, text_extracted: 0 });
    expect(complete.amountField.status).toBe("not_found");
    expect(complete.amountField.evidence).toEqual([]);
  });

  it("첨부 상태 정보가 없으면 원문 미기재로 단정하지 않는다", () => {
    const summary = noticeSummary([section("m1", "apply_method", "API", "온라인 접수")]);
    expect(summary.amountField.status).toBe("source_unknown");
  });

  it("KSTARTUP:179740의 투자유치 실적을 지원금으로 내보내지 않고 structured 접수일을 우선한다", () => {
    const summary = noticeSummary([
      section("title", "title_summary", "API", "용인시산업진흥원 2026년 제5차 창업지원센터 입주기업 모집공고"),
      section("purpose", "title_body", "API", "용인시산업진흥원은 창업지원센터 입주기업을 모집합니다."),
      section("benefit", "support_details", "API", "창업지원센터 입주기업 42억원 규모의 투자유치 실적 달성\n전문 액셀러레이터 컨설팅 및 공용 장비를 지원합니다."),
      section("method", "apply_method", "API", "온라인 접수: https://example.test/apply"),
    ], { count: null, text_extracted: 0, note: "첨부 원문 미확보" }, "용인시산업진흥원 2026년 제5차 창업지원센터 입주기업 모집공고", {
      application_start: "2026-11-05", application_end: "2026-11-25", period_status: "CLOSED",
    });
    expect(summary.purpose.evidence.map((x) => x.text)).not.toContain("용인시산업진흥원 2026년 제5차 창업지원센터 입주기업 모집공고");
    expect(summary.amountField.evidence).toEqual([]);
    expect(summary.amountField.status).toBe("attachment_unavailable");
    expect(summary.period.status).toBe("structured");
  });

  it("KSTARTUP:178208의 기업 한도와 적용 비율의 단서를 원문 그대로 보존한다", () => {
    const summary = noticeSummary([
      section("k178208", "support_details", "API", "기업당 최대 2억 원 지원\n총 사업비의 20% 이상 민간부담금(현금 또는 현물) 매칭 필수\n단, 중견기업은 총사업비의 40% 이상 매칭"),
      section("method", "apply_method", "API", "이메일 접수: son@example.test"),
    ], { count: null, text_extracted: 0, note: "첨부 원문 미확보" }, undefined, {
      application_start: "2026-06-22", deadline: "2026-07-17", period_status: "CLOSED",
    });
    expect(summary.amountField.evidence.map((x) => x.amountKind)).toEqual(["enterprise_cap", "rate_or_match", "rate_or_match"]);
    expect(summary.selfPayField.evidence.map((x) => x.text)).toEqual([
      "총 사업비의 20% 이상 민간부담금(현금 또는 현물) 매칭 필수",
      "단, 중견기업은 총사업비의 40% 이상 매칭",
    ]);
    expect(summary.period.status).toBe("structured");
  });

  it("BIZINFO:PBLN_000000000118017의 전체 규모와 기업별 한도를 분리한다", () => {
    const summary = noticeSummary([
      section("budget", "att_benefit@f0-1", "ATTACHMENT", "지원규모 : 1조 3,200억원(은행협조융자)"),
      section("cap", "att_benefit@f0-2", "ATTACHMENT", "지원한도 : 기업당 최저 2억원 ~ 최대 100억원(기업별 심사기준에 따라 다름)"),
      section("period", "att_period@f0-3", "ATTACHMENT", "신청기간 : 2026. 2. 2.(월) 14시 ~ 재원 소진 시까지"),
      section("method", "apply_method", "API", "온라인 또는 방문 접수\n온라인 접수 : 비즈오케이"),
    ], { count: 1, text_extracted: 1 }, "인천 중소기업육성자금 지원계획", { period_status: "OPEN_NO_DATE_DEADLINE" });
    expect(summary.amountField.evidence.map((x) => x.amountKind)).toEqual(["program_budget", "enterprise_cap"]);
    expect(summary.amountField.evidence.map((x) => x.text)).toEqual([
      "지원규모 : 1조 3,200억원(은행협조융자)",
      "지원한도 : 기업당 최저 2억원 ~ 최대 100억원(기업별 심사기준에 따라 다름)",
    ]);
    expect(summary.period.evidence.map((x) => x.text)).toEqual(["신청기간 : 2026. 2. 2.(월) 14시 ~ 재원 소진 시까지"]);
  });

  it("BIZINFO:PBLN_000000000128177의 분야별 한도·지원율 문맥을 보존한다", () => {
    const summary = noticeSummary([
      section("farm", "att_benefit@f0-961", "ATTACHMENT", "(시설농업 분야) 시설하우스 신축 지원 등 개소당 6억원 이내(50% 지원)\n(노지농업, 체험·가공) 개소당 3억원 이내(50% 지원)\n(기타창농) 개소당 2억원 이내(50% 지원)"),
      section("method", "apply_method", "API", "방문 접수 - 접수처: 농업기술센터"),
    ], { count: 3, text_extracted: 1 }, undefined, {
      application_start: "2026-11-24", deadline: "2026-12-22", period_status: "OPEN_WITH_DEADLINE",
    });
    expect(summary.amountField.evidence.map((x) => x.amountKind)).toEqual(["sector_cap", "sector_cap", "sector_cap"]);
    expect(summary.period.evidence).toEqual([]);
    expect(summary.period.status).toBe("structured");
  });

  it("BIZINFO:PBLN_000000000128167의 융자 이차보전과 날짜를 구분한다", () => {
    const summary = noticeSummary([
      section("period", "att_period@f0-39", "ATTACHMENT", "접수기간 : 2026. 12. 1. (화) ~ 12. 7. (월)"),
      section("money", "att_benefit@f0-110", "ATTACHMENT", "일반 2.5%, 우대 4% 이자 지원(3년간)\n추천한도: 시설투자금액의 75% 범위 내\n일반업체 5억원 이내, 우대업체 7억원 이내"),
      section("method", "apply_method", "API", "온라인 접수(구미시기업지원IT포털)"),
    ], { count: 1, text_extracted: 1 }, "구미시 시설자금 융자", {
      application_start: "2026-12-01", application_end: "2026-12-07", period_status: "OPEN_WITH_DEADLINE",
    });
    expect(summary.period.status).toBe("structured");
    expect(summary.period.evidence).toEqual([]);
    expect(summary.amountField.evidence.map((x) => x.amountKind)).toEqual(["loan", "rate_or_match", "enterprise_cap"]);
  });

  it("접수 방법은 기간으로 읽지 않고 날짜·상시·예산 소진 표현만 보존한다", () => {
    const summary = noticeSummary([
      section("m1", "apply_method", "API", "온라인 접수: https://example.test/2026/02/02/apply"),
      section("p1", "att_period@f0-1", "ATTACHMENT", "신청기간: 2026. 2. 2. ~ 2026. 3. 5."),
      section("p2", "att_period@f0-2", "ATTACHMENT", "상시 모집, 예산 소진 시까지 접수"),
      section("p3", "att_period@f0-3", "ATTACHMENT", "선정 발표: 2026. 4. 1. / 사업 수행기간: 2026. 5. ~ 12."),
      section("p4", "att_period@f0-4", "ATTACHMENT", "공고기간: 2026. 1. ~ 2."),
    ], { count: 3, text_extracted: 3 });
    expect(summary.period.evidence.map((x) => x.text)).toEqual([
      "신청기간: 2026. 2. 2. ~ 2026. 3. 5.",
      "상시 모집, 예산 소진 시까지 접수",
    ]);
  });

  it("구조화 날짜와 원문 날짜가 충돌하면 확정하지 않는다", () => {
    const summary = noticeSummary([
      section("p1", "att_period@f0-1", "ATTACHMENT", "접수기간: 2026. 2. 2. ~ 2026. 3. 5."),
      section("m1", "apply_method", "API", "이메일 접수"),
    ], { count: 1, text_extracted: 1 }, undefined, {
      application_start: "2026-02-03", application_end: "2026-03-05",
    });
    expect(summary.period.status).toBe("needs_confirmation");
    expect(summary.period.evidence[0].text).toContain("2026. 2. 2.");
  });

  it("월 단위 접수 구간과 복수 회차는 하나로 합치지 않고 확인 필요로 남긴다", () => {
    const summary = noticeSummary([
      section("p1", "att_period@f0-1", "ATTACHMENT", "1차 접수기간: 2026. 1. ~ 2. 접수"),
      section("p2", "att_period@f0-2", "ATTACHMENT", "2차 접수기간: 2026. 3. ~ 4. 접수"),
    ], { count: 2, text_extracted: 2 });
    expect(summary.period.status).toBe("needs_confirmation");
    expect(summary.period.evidence).toHaveLength(2);
  });

  it("구조화 날짜가 한 회차와 맞아도 별도 회차를 숨기거나 확정하지 않는다", () => {
    const summary = noticeSummary([
      section("p1", "att_period@f0-1", "ATTACHMENT", "1차 접수기간: 2026. 2. 2. ~ 2026. 3. 5."),
      section("p2", "att_period@f0-2", "ATTACHMENT", "2차 접수기간: 2026. 4. 1. ~ 2026. 4. 10."),
    ], { count: 2, text_extracted: 2 }, undefined, {
      application_start: "2026-02-02", deadline: "2026-03-05",
    });
    expect(summary.period.status).toBe("needs_confirmation");
    expect(summary.period.evidence).toHaveLength(2);
  });

  it("과거 성과·수수료·기업 기준금액을 지원금으로 포함하지 않는다", () => {
    const summary = noticeSummary([
      section("x1", "support_details", "API", "입주기업 42억원 규모의 투자유치 실적 달성"),
      section("x2", "att_benefit@f0-1", "ATTACHMENT", "평가수수료 30만원은 기업이 부담합니다."),
      section("x3", "att_benefit@f0-2", "ATTACHMENT", "최근 매출액 기준 10억원 이상인 기업"),
      section("x4", "att_benefit@f0-3", "ATTACHMENT", "기업당 최대 2억원 지원"),
    ], { count: 1, text_extracted: 1 });
    expect(summary.amountField.evidence.map((x) => x.text)).toEqual(["기업당 최대 2억원 지원"]);
    expect(summary.amountField.evidence[0].amountKind).toBe("enterprise_cap");
  });

  it("정확한 최종 발표 날짜를 잡고 마감·평가·협약 날짜는 섞지 않는다", () => {
    const summary = noticeSummary([
      section("schedule", "evaluation", "API", "신청 마감: 2026. 1. 10.\n서류평가: 2026. 1. 20.\n최종 선정 결과 발표: 2026. 1. 28.\n협약 체결: 2026. 2. 5."),
    ], { count: 0, text_extracted: 0 });
    expect(summary.selectionResult.status).toBe("found");
    expect(summary.selectionResult.kind).toBe("date");
    expect(summary.selectionResult.evidence.map((x) => x.text)).toEqual(["최종 선정 결과 발표: 2026. 1. 28."]);
  });

  it("월 중·월말 등 예정 시기는 연도를 보충하지 않고 원문 그대로 둔다", () => {
    const summary = noticeSummary([
      section("schedule", "evaluation", "API", "최종 합격자 발표 예정: 3월 말"),
    ], { count: 0, text_extracted: 0 });
    expect(summary.selectionResult.status).toBe("found");
    expect(summary.selectionResult.kind).toBe("expected");
    expect(summary.selectionResult.evidence[0].text).toBe("최종 합격자 발표 예정: 3월 말");
  });

  it("정확한 날짜라도 예정 또는 변경 가능이라고 쓰였으면 확정 일정처럼 표시하지 않는다", () => {
    const summary = noticeSummary([
      section("schedule", "evaluation", "API", "선정 결과 발표 예정: 2026. 3. 15. (일정 변경 가능)"),
    ], { count: 0, text_extracted: 0 });
    expect(summary.selectionResult.kind).toBe("expected");
  });

  it("개별 통보만 있으면 발표 방식으로 분류한다", () => {
    const summary = noticeSummary([
      section("notify", "att_criterion@f0-4", "ATTACHMENT", "최종 선정 결과는 담당자 이메일로 개별 통보합니다."),
    ], { count: 1, text_extracted: 1 });
    expect(summary.selectionResult.status).toBe("found");
    expect(summary.selectionResult.kind).toBe("method_only");
  });

  it("확보 원문에 없으면 미기재와 첨부 미확보를 구분한다", () => {
    const complete = noticeSummary([section("body", "title_body", "API", "사업 목적을 설명합니다.")], { count: 0, text_extracted: 0 });
    const partial = noticeSummary([section("body", "title_body", "API", "사업 목적을 설명합니다.")], { count: 2, text_extracted: 1 });
    expect(complete.selectionResult.status).toBe("not_found");
    expect(partial.selectionResult.status).toBe("attachment_unavailable");
  });

  it("최종 일정이 복수이거나 차수 표현이 있으면 확인 필요로 남긴다", () => {
    const multiple = noticeSummary([
      section("p1", "evaluation", "API", "선정결과 발표: 2026. 2. 10."),
      section("p2", "att_criterion@f0-3", "ATTACHMENT", "최종 선정결과 발표: 2026. 2. 20."),
    ], { count: 1, text_extracted: 1 });
    const staged = noticeSummary([
      section("p3", "evaluation", "API", "2차 선정결과 발표 예정: 2026. 2. 20."),
    ], { count: 0, text_extracted: 0 });
    expect(multiple.selectionResult.status).toBe("needs_confirmation");
    expect(multiple.selectionResult.evidence).toHaveLength(2);
    expect(staged.selectionResult.status).toBe("needs_confirmation");
  });

  it("1차 서류평가 결과를 최종 선정 발표로 취급하지 않는다", () => {
    const summary = noticeSummary([
      section("first", "evaluation", "API", "1차 서류평가 합격자 발표: 2026. 2. 10."),
    ], { count: 0, text_extracted: 0 });
    expect(summary.selectionResult.status).toBe("not_found");
  });

  it("날짜가 결과 문구 다음 줄에 있어도 같은 청크에서 근거를 연결한다", () => {
    const summary = noticeSummary([
      section("together", "evaluation", "API", "선정 주요 일정\n[서류심사 - 최종 결과 발표]\n2026.10.30\n[오리엔테이션] 2026. 11. 10. 예정"),
    ], { count: 0, text_extracted: 0 });
    expect(summary.selectionResult.status).toBe("found");
    expect(summary.selectionResult.evidence[0].text).toContain("2026.10.30");
  });

  it("실제 K-Startup 및 기업마당 원문 표현을 인식한다", () => {
    const startup = noticeSummary([
      section("k179897", "evaluation", "API", "-최종 선정결과 발표 : 평가 후 3일 이내 (이메일로 개별 통보)"),
    ], { count: null, text_extracted: 0, note: "K-Startup 첨부 미확보" });
    const bizinfo = noticeSummary([
      section("b127940", "att_criterion@f0-4940", "ATTACHMENT", "□ 선정평가 결과 발표\nㅇ 선정평가 결과는 지원신청서에 기재된 담당자의 연락처와 e-mail을 통해 개별 통보하며"),
    ], { count: 1, text_extracted: 1 });
    expect(startup.selectionResult.kind).toBe("expected");
    expect(bizinfo.selectionResult.kind).toBe("method_only");
  });

  it("발표평가 결과 발표는 인식하되 평가 행사일과 선정 후 후속 일정은 제외한다", () => {
    const summary = noticeSummary([
      section("schedule", "evaluation", "API", "서면평가 결과 발표: 2026. 11. 25.\n발표평가: 2026. 11. 30.\n발표평가 결과 발표: 2026. 12. 2."),
    ], { count: 0, text_extracted: 0 });
    expect(summary.selectionResult.status).toBe("found");
    expect(summary.selectionResult.evidence.map((x) => x.text)).toEqual(["발표평가 결과 발표: 2026. 12. 2."]);

    const conditional = noticeSummary([
      section("eligibility", "att_eligibility@f0-1", "ATTACHMENT", "최종 선정발표 이후 30일 이내 퇴직 예정자는 신청 가능"),
      section("schedule", "evaluation", "API", "최종 결과 발표 후 정확한 오리엔테이션 일정 안내 예정"),
    ], { count: 0, text_extracted: 0 });
    expect(conditional.selectionResult.status).toBe("not_found");
  });
});
