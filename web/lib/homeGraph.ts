// 홈 화면 관계 그래프(components/HomeGraph.tsx)의 데이터 모양과 순수 함수. 데이터는 public/home-graph.json
// (tools/build_home_graph.py가 data/graph에서 만든 공고·기관·대상·지역·법령 샘플). 화면 없이 시험한다(tests/homeGraph.test.ts).

export type Kind = "notice" | "org" | "target" | "region" | "law";
export type GNode = { id: string; kind: Kind; label: string; title?: string; source?: string | null; deadline?: string | null; doc_kind?: string | null };
export type GLink = { source: string; target: string; kind: string };
export type HomeGraphData = { built_from?: string; counts?: Partial<Record<Kind, number>>; nodes: GNode[]; links: GLink[] };

// 색은 파랑 한 가족의 명도 차이로만 나눈다(2026-12-16 디자인 정리: 다색이 화면의 절제된 색 규칙과 부딪혔다).
// 큰 허브(법령·대상·지역)는 크기로도 구분되고, 진한 남색(기관)부터 옅은 하늘색(지역)까지 순서대로 밝아진다
export const KINDS: { kind: Kind; label: string; color: string; size: number }[] = [
  { kind: "notice", label: "공고", color: "#2b63f0", size: 3.2 },
  { kind: "org", label: "기관", color: "#14275f", size: 3.6 },
  { kind: "target", label: "신청 대상", color: "#6f99ff", size: 5.6 },
  { kind: "region", label: "지역", color: "#9db8f6", size: 5.2 },
  { kind: "law", label: "법령", color: "#0a72b8", size: 6.4 },
];
const BY_KIND = Object.fromEntries(KINDS.map((k) => [k.kind, k])) as Record<Kind, (typeof KINDS)[number]>;

export const kindColor = (k: Kind): string => BY_KIND[k]?.color ?? "#888";
export const kindLabel = (k: Kind): string => BY_KIND[k]?.label ?? k;

/** 이어진 수가 많을수록 조금 크게(허브가 눈에 띄게). 반지름은 그래프 좌표 단위. */
export function nodeRadius(kind: Kind, degree: number): number {
  const base = BY_KIND[kind]?.size ?? 4;
  return base + Math.min(6, Math.sqrt(Math.max(0, degree)) * (kind === "notice" ? 0.4 : 0.9));
}

/** 링크 끝은 문자열이거나(처음) 엔진이 바꿔 넣은 노드 객체다. */
export function endId(end: string | number | { id?: string | number } | undefined | null): string {
  if (end == null) return "";
  return typeof end === "object" ? String(end.id ?? "") : String(end);
}

/** 노드별 이웃 ID 집합과 차수. */
export function neighbors(links: { source: unknown; target: unknown }[]): { adj: Map<string, Set<string>>; degree: Map<string, number> } {
  const adj = new Map<string, Set<string>>();
  for (const l of links) {
    const a = endId(l.source as string), b = endId(l.target as string);
    if (!a || !b) continue;
    if (!adj.has(a)) adj.set(a, new Set());
    if (!adj.has(b)) adj.set(b, new Set());
    adj.get(a)!.add(b);
    adj.get(b)!.add(a);
  }
  const degree = new Map<string, number>();
  adj.forEach((s, k) => degree.set(k, s.size));
  return { adj, degree };
}

/** 이름표를 그릴지: 대상·지역·법령은 늘, 기관은 조금 확대하면, 공고는 많이 확대하거나 강조됐을 때. */
export function showLabel(kind: Kind, scale: number, highlighted: boolean): boolean {
  if (highlighted) return true;
  if (kind === "law" || kind === "target") return scale >= 0.4;
  if (kind === "region") return scale >= 0.9; // 시도 이름은 많아서 조금 확대해야 보인다
  if (kind === "org") return scale >= 2.2;
  return scale >= 3.2;
}

/** 숨긴 종류를 빼고, 양끝이 남은 링크만 둔다. */
export function filterGraph(g: HomeGraphData, hidden: ReadonlySet<Kind>): HomeGraphData {
  if (hidden.size === 0) return g;
  const nodes = g.nodes.filter((n) => !hidden.has(n.kind));
  const keep = new Set(nodes.map((n) => n.id));
  return { ...g, nodes, links: g.links.filter((l) => keep.has(endId(l.source)) && keep.has(endId(l.target))) };
}
