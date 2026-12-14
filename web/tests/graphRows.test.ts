import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { GraphRows, graphRest } from "@/components/ChatResult";
import { buildTurn } from "@/lib/chat";

const ev = {
  type: "graph_rows",
  agent: "graph_query",
  total: 50,
  relations: ["인용 법령"],
  rows: [
    { text: "문경시 1인 창조기업 · 마감 2026-12-14 · 출처 K-Startup", notice_id: "KSTARTUP:1", title: "문경시 1인 창조기업", deadline: "2026-12-14" },
    { text: "이름: 중소기업" },
  ],
};

describe("그래프 질의 결과 목록", () => {
  it("buildTurn이 graph_rows를 담는다", () => {
    expect(buildTurn([ev]).graphRows?.total).toBe(50);
  });
  it("공고는 상세 링크로, 나머지는 글로", () => {
    const html = renderToStaticMarkup(createElement(GraphRows, { e: ev }));
    expect(html).toContain('href="/notices/KSTARTUP%3A1"');
    expect(html).toContain("마감 2026-12-14");
    expect(html).toContain("따라간 관계: 인용 법령");
    expect(html).toContain("이름: 중소기업");
    expect(html).toContain("외 48건");
  });
  it("제목·마감 말고 나머지 조각만", () => {
    expect(graphRest(ev.rows[0])).toBe("출처 K-Startup");
  });
});
