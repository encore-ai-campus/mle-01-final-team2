"use client";
// 지역 개념 목록(GET /api/concepts?scheme=region)을 시도 → 시군구 두 단계로 나눈다. 값은 늘 개념 ID(REGION:{10자리 코드})다.
// 그래프(neo4j)는 level·parent를 주고, 내장 사전(local)은 주지 않으므로 코드 앞 2자리(시도)로도 묶는다.
import { apiFetch } from "@/lib/auth";

export type Region = { id: string; name: string; full_name: string | null; level: string | null; parent?: string | null };
export type RegionLoad = { items: Region[]; source: string; login?: boolean };

let cache: { token: string; p: Promise<RegionLoad> } | null = null;

/** 로그인 토큰이 바뀌면 다시 부른다. 실패는 캐시하지 않는다 */
export function loadRegions(token: string): Promise<RegionLoad> {
  if (cache && cache.token === token) return cache.p;
  const p = apiFetch("/api/concepts?scheme=region")
    .then(async (r) => {
      if (r.status === 401) return { items: [], source: "login", login: true };
      if (!r.ok) throw new Error(String(r.status));
      const d = await r.json();
      return { items: ((d.items ?? []) as Region[]).filter((x) => x.level !== "GROUP"), source: String(d.source ?? "") };
    })
    .catch(() => {
      cache = null;
      return { items: [], source: "unavailable" };
    });
  cache = { token, p };
  return p;
}

const code = (id: string) => /^REGION:(\d{10})$/.exec(id)?.[1] ?? null;
/** 시도 ID: 코드 앞 2자리 + 0 여덟 개 */
export const sidoOf = (id: string) => {
  const c = code(id);
  return c ? `REGION:${c.slice(0, 2)}00000000` : null;
};
const isSido = (r: Region) => r.level === "SIDO" || (r.level == null && code(r.id)?.endsWith("00000000") === true);

export type SidoGroup = { sido: Region; children: { id: string; label: string }[] };

/** 시도별로 시군구(일반구 포함)를 묶는다. 전국·묶음·코드 없는 항목은 빠진다 */
export function groupRegions(items: Region[]): SidoGroup[] {
  const byId = new Map(items.map((r) => [r.id, r]));
  const groups = new Map<string, SidoGroup>();
  for (const r of items) if (isSido(r) && code(r.id)) groups.set(r.id, { sido: r, children: [] });
  for (const r of items) {
    if (isSido(r) || !code(r.id)) continue;
    const g = groups.get(sidoOf(r.id)!);
    if (!g) continue;
    const sidoName = g.sido.full_name ?? g.sido.name;
    let label = r.full_name ? r.full_name.replace(sidoName, "").trim() : r.name;
    // 내장 사전은 full_name이 없어 일반구(예: 장안구)만 나온다 → 상위 시 이름을 붙인다
    if (!r.full_name) {
      const c = code(r.id)!;
      const parentId = r.parent ?? `REGION:${c.slice(0, 4)}0${"0".repeat(5)}`;
      const parent = parentId !== r.id && parentId !== g.sido.id ? byId.get(parentId) : undefined;
      if (parent) label = `${parent.name} ${r.name}`;
    }
    g.children.push({ id: r.id, label: label || r.name });
  }
  const list = [...groups.values()];
  for (const g of list) g.children.sort((a, b) => a.id.localeCompare(b.id));
  return list.sort((a, b) => sidoRank(a.sido.id) - sidoRank(b.sido.id) || a.sido.id.localeCompare(b.sido.id));
}

// 시도는 흔히 보는 순서(서울·부산·…·제주)로. 코드 순으로 두면 새로 생긴 시도(예: 전남광주통합특별시)가 서울 바로 다음에 와서 헷갈린다(2026-12-15).
// 목록에 없는 코드는 맨 뒤로 보낸다. 강원·전북은 옛 코드(42·45)와 새 코드(51·52)를 모두 둔다
const SIDO_ORDER = ["11", "26", "27", "28", "29", "30", "31", "36", "41", "42", "51", "43", "44", "45", "52", "46", "47", "48", "50"];
export function sidoRank(id: string): number {
  const i = SIDO_ORDER.indexOf(code(id)?.slice(0, 2) ?? "");
  return i < 0 ? SIDO_ORDER.length : i;
}

/** 개념 ID → 사람이 읽는 이름(예: 서울특별시 성동구). 모르면 null */
export function regionName(items: Region[], id: string): string | null {
  const r = items.find((x) => x.id === id);
  if (!r) return null;
  if (r.full_name) return r.full_name;
  const s = sidoOf(id);
  const sido = s && s !== id ? items.find((x) => x.id === s) : undefined;
  return sido ? `${sido.name} ${r.name}` : r.name;
}
