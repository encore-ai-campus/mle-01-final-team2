import { describe, expect, it } from "vitest";
import { answerTokens, plainCodes } from "@/lib/chat";
import { REASON } from "@/lib/labels";
import { firstLine, noticeSummary } from "@/lib/summary";
import { reasonParts } from "@/lib/reason";

describe("plainCodes", () => {
  it("판정·조건 코드를 화면 말로 바꾼다", () => {
    expect(plainCodes("판정은 NEEDS_CHECK입니다")).toBe("판정은 확인 필요입니다");
    expect(plainCodes("NOT_ELIGIBLE, ELIGIBLE, UNKNOWN")).toBe("조건 미충족, 조건 충족(참고), 모름");
  });
  it("코드와 말이 겹치면 하나만 남긴다", () => {
    expect(plainCodes("확인 필요(NEEDS_CHECK)")).toBe("확인 필요");
    expect(plainCodes("NEEDS_CHECK(확인 필요) 공고")).toBe("확인 필요 공고");
  });
  it("임시 통과 코드도 화면 말로 바꾼다", () => {
    expect(plainCodes("사유: PROVISIONAL_PASS")).toBe("사유: 임시 통과");
    expect(REASON.PROVISIONAL_PASS).not.toContain("PROVISIONAL");
  });
  it("인용 id는 건드리지 않는다", () => {
    const t = answerTokens("NEEDS_CHECK입니다[c#1].", new Set(["c#1"]));
    expect(t).toEqual([{ kind: "text", text: "확인 필요입니다" }, { kind: "cite", id: "c#1" }, { kind: "text", text: "." }]);
  });
});

describe("쪽 구분 표시", () => {
  it("'=== p.3 ===' 줄은 건너뛴다", () => {
    expect(firstLine("=== p.3 ===\n온라인 접수(기업마당)")).toBe("온라인 접수(기업마당)");
    expect(noticeSummary([{ section: "apply_method", text: "=== p.2 === 이메일 제출" }]).method).toBe("이메일 제출");
  });
});

describe("추천 이유", () => {
  const base = { verdict: "NEEDS_CHECK", conditions: [], region_label: "서울" };
  it("시도만 맞으면 내 지역이라 단정하지 않는다", () => {
    const parts = reasonParts(base, { userSido: "서울" });
    expect(parts.join(" · ")).not.toContain("내 지역");
    expect(parts.join(" · ")).not.toContain("막는 조건 없음");
    expect(parts[0]).toContain("원문 확인");
  });
});
