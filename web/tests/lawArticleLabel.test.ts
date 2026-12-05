// 법령 근거 표시(lib/chat lawArticleLabel). 2026-12-05 운영 챗봇 시험에서 "제2조 제1항~제3항조", "제[별표 1]조"로 보이던 문제의 회귀 시험.
import { describe, expect, it } from "vitest";

import { lawArticleLabel } from "@/lib/chat";

describe("lawArticleLabel", () => {
  it("조 번호만 오면 제○조로 감싼다", () => {
    expect(lawArticleLabel("중소기업기본법", "2")).toBe("중소기업기본법 제2조");
    expect(lawArticleLabel("중소기업기본법", "2의2", "정의")).toBe("중소기업기본법 제2조의2(정의)");
    expect(lawArticleLabel("중소기업기본법", "제2조")).toBe("중소기업기본법 제2조");
  });

  it("조항 문구는 그대로 둔다(조를 덧붙이지 않는다)", () => {
    expect(lawArticleLabel("중소기업기본법", "제2조 제1항~제3항")).toBe("중소기업기본법 제2조 제1항~제3항");
  });

  it("별표는 괄호를 벗기고 제·조를 붙이지 않는다", () => {
    expect(lawArticleLabel("1인 창조기업 육성에 관한 법률 시행령", "[별표 1]", "1인 창조기업 범위에서 제외되는 업종(제2조제1항 관련)")).toBe(
      "1인 창조기업 육성에 관한 법률 시행령 별표 1(1인 창조기업 범위에서 제외되는 업종(제2조제1항 관련))",
    );
  });

  it("조 번호가 비면 법령 이름만", () => {
    expect(lawArticleLabel("중소기업기본법", "")).toBe("중소기업기본법");
  });
});
