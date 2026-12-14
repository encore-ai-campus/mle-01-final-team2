import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { endId, filterGraph, KINDS, neighbors, nodeRadius, showLabel, type HomeGraphData } from "@/lib/homeGraph";

const g: HomeGraphData = {
  nodes: [
    { id: "N1", kind: "notice", label: "공고1" },
    { id: "O1", kind: "org", label: "기관1" },
    { id: "T1", kind: "target", label: "중소기업" },
    { id: "L1", kind: "law", label: "중소기업기본법" },
  ],
  links: [
    { source: "N1", target: "O1", kind: "ANNOUNCED_BY" },
    { source: "N1", target: "T1", kind: "FOR" },
    { source: "T1", target: "L1", kind: "DEFINED_IN" },
  ],
};

describe("홈 그래프 도우미", () => {
  it("링크 끝 ID(문자열·노드 객체)", () => {
    expect(endId("A")).toBe("A");
    expect(endId({ id: "B" })).toBe("B");
    expect(endId(null)).toBe("");
  });
  it("이웃과 차수", () => {
    const { adj, degree } = neighbors(g.links);
    expect([...adj.get("T1")!].sort()).toEqual(["L1", "N1"]);
    expect(degree.get("N1")).toBe(2);
  });
  it("종류 숨기면 끊긴 링크도 뺀다", () => {
    const f = filterGraph(g, new Set(["org"]));
    expect(f.nodes.map((n) => n.id)).toEqual(["N1", "T1", "L1"]);
    expect(f.links).toHaveLength(2);
    expect(filterGraph(g, new Set())).toBe(g);
  });
  it("허브가 더 크고 이름표 규칙", () => {
    expect(nodeRadius("law", 9)).toBeGreaterThan(nodeRadius("law", 1));
    expect(nodeRadius("notice", 2)).toBeLessThan(nodeRadius("law", 2));
    expect(showLabel("law", 1, false)).toBe(true);
    expect(showLabel("region", 0.5, false)).toBe(false);
    expect(showLabel("region", 1, false)).toBe(true);
    expect(showLabel("notice", 1, false)).toBe(false);
    expect(showLabel("notice", 1, true)).toBe(true);
  });
});

describe("public/home-graph.json", () => {
  const root = dirname(dirname(fileURLToPath(import.meta.url)));
  const data = JSON.parse(readFileSync(join(root, "public", "home-graph.json"), "utf-8")) as HomeGraphData;
  it("다섯 종류가 다 있고 모바일용으로 작다", () => {
    const kinds = new Set(data.nodes.map((n) => n.kind));
    for (const k of KINDS) expect(kinds.has(k.kind)).toBe(true);
    expect(data.nodes.length).toBeLessThanOrEqual(200);
  });
  it("링크 양끝이 모두 노드에 있다", () => {
    const ids = new Set(data.nodes.map((n) => n.id));
    for (const l of data.links) {
      expect(ids.has(l.source)).toBe(true);
      expect(ids.has(l.target)).toBe(true);
    }
  });
});
