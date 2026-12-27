import { describe, expect, it } from "vitest";
import { koreanLabels } from "@/components/PathGraph";
import { noticeSummary } from "@/lib/summary";

describe("그래프 노드 이름", () => {
  it("조건은 속성·연산자를 한국어로, 조문은 '제2조(정의)'로", () => {
    const g = koreanLabels({
      nodes: [
        { id: "c1", kind: "Condition", label: "region WITHIN", attribute: "region", operator: "WITHIN" },
        { id: "c2", kind: "Condition", label: "business_age LT", attribute: "business_age", operator: "LT" },
        { id: "a1", kind: "LawArticle", label: "2 정의", article_no: "2", article_title: "정의" },
        { id: "a2", kind: "LawAppendix", label: "[별표 1] 범위", article_no: "[별표 1]", article_title: "범위" },
        { id: "k", kind: "Concept", label: "서울특별시" },
        { id: "r", kind: "Requirement", label: "요건 G1 (AND)" },
        { id: "q", kind: "Condition", label: "x", attribute: "qualitative_condition", operator: "EXISTS" },
      ],
      edges: [],
    });
    expect(g.nodes.map((n) => n.label)).toEqual(["지역 포함", "업력 미만", "제2조(정의)", "별표 1(범위)", "서울특별시", "요건 G1 (모두 충족)", "직접 확인할 조건"]);
  });
});

describe("신청 방법 칸", () => {
  it("구역 제목 줄은 건너뛴다", () => {
    const sum = noticeSummary([{ section: "apply_method", text: "4 신청 방법 및 제출서류\n온라인 접수(기업마당 누리집)" }]);
    expect(sum.method).toBe("온라인 접수(기업마당 누리집)");
    expect(noticeSummary([{ section: "apply_method", text: "신청방법\n이메일 제출" }]).method).toBe("이메일 제출");
  });
});
