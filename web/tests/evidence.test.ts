import { describe, expect, it } from "vitest";
import { evidenceView, highlightPhrases } from "@/lib/evidence";

describe("evidenceView", () => {
  it("구조화 필드 근거(필드=값)를 화면 이름과 값으로 바꾼다", () => {
    expect(evidenceView("supt_regin=전국")).toEqual({ kind: "FIELD", label: "지원 지역: 전국", raw: "supt_regin=전국" });
    expect(evidenceView("biz_enyy=1년미만,2년미만,3년미만").label).toBe("업력: 1년미만, 2년미만, 3년미만");
    expect(evidenceView("biz_trgt_age=만 20세 이상 ~ 만 39세 이하,만 40세 이상").label).toBe("대표자 나이: 만 20세 이상 ~ 만 39세 이하, 만 40세 이상");
    expect(evidenceView("aply_trgt=일반기업,대학생").label).toBe("신청 대상: 일반기업, 대학생");
    expect(evidenceView("jurisdiction_org_sido=경상남도").label).toBe("주관 기관 소재지(지역으로 봄): 경상남도");
  });
  it("모르는 필드도 코드 대신 '공고 등록 정보'로 보인다", () => {
    const v = evidenceView("new_field=값1,값2");
    expect(v.kind).toBe("FIELD");
    expect(v.label).toBe("공고 등록 정보: 값1, 값2");
    expect(v.label).not.toContain("new_field");
  });
  it("원문 문장은 그대로 둔다(문장 안의 '='도 필드로 보지 않는다)", () => {
    expect(evidenceView("서울 소재 중소기업")).toEqual({ kind: "QUOTE", label: "서울 소재 중소기업", raw: "서울 소재 중소기업" });
    expect(evidenceView("매출액 = 10억 원 이하").kind).toBe("QUOTE");
    expect(evidenceView("  ").kind).toBe("NONE");
    expect(evidenceView(undefined).kind).toBe("NONE");
  });
});

describe("highlightPhrases", () => {
  it("원문 문장만, 4자 이상만, 한 번씩", () => {
    expect(highlightPhrases(["supt_regin=전국", "서울 소재 중소기업", "서울 소재 중소기업", "중소", null])).toEqual(["서울 소재 중소기업"]);
  });
});
