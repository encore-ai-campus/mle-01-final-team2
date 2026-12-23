// 전체 공고 둘러보기(NoticeBrowser)의 필터·정렬·쪽 ↔ 주소 쿼리. 뒤로 가기·링크 공유가 같은 화면을 보이게 한다.
// 정렬 키는 백엔드 GET /api/notices의 sort와 같다(api/routers/notices.py). 화면 없이 시험한다(tests/noticeQuery.test.ts).
import { clampPage } from "@/lib/paging";

export const SORTS = [
  { key: "deadline", label: "마감 임박순" },
  { key: "closing_last", label: "마감 늦은순" },
  { key: "latest", label: "최신 등록순" },
  { key: "amount", label: "지원 금액 큰순" },
  { key: "relevance", label: "관련도순(검색어)" },
  { key: "organization", label: "기관명순" },
  { key: "title", label: "공고명순" },
] as const;
export type Sort = (typeof SORTS)[number]["key"];
export const DEFAULT_SORT: Sort = "deadline";

export function isSort(v: unknown): v is Sort {
  return typeof v === "string" && SORTS.some((s) => s.key === v);
}

export type Draft = { q: string; source: string; include_closed: boolean; region: string; soon: boolean; sort: Sort };
export type Filter = Draft & { page: number };
export const EMPTY_DRAFT: Draft = { q: "", source: "", include_closed: false, region: "", soon: false, sort: DEFAULT_SORT };

/** 주소 쿼리 → 필터. 모르는 값은 기본값. sort=recent(백엔드 별칭)는 latest로 읽는다. */
export function parseListQuery(search: string): Filter {
  const sp = new URLSearchParams(search);
  const src = sp.get("source");
  const rawSort = sp.get("sort") === "recent" ? "latest" : sp.get("sort");
  return {
    q: (sp.get("q") ?? "").slice(0, 100),
    source: src === "BIZINFO" || src === "KSTARTUP" || src === "SMES24" ? src : "",
    region: (sp.get("region") ?? "").slice(0, 40),
    soon: sp.get("soon") === "1",
    include_closed: sp.get("closed") === "1",
    sort: isSort(rawSort) ? rawSort : DEFAULT_SORT,
    page: clampPage(sp.get("page")),
  };
}

/** 필터 → 주소 쿼리(기본값은 빼서 짧게). 이 화면 밖 파라미터(view 등)는 base에서 그대로 둔다. */
export function listQueryString(f: Filter, base = ""): string {
  const sp = new URLSearchParams(base);
  for (const k of ["q", "source", "region", "soon", "closed", "sort", "page"]) sp.delete(k);
  if (f.q.trim()) sp.set("q", f.q.trim());
  if (f.source) sp.set("source", f.source);
  if (f.region) sp.set("region", f.region);
  if (f.soon) sp.set("soon", "1");
  if (f.include_closed) sp.set("closed", "1");
  if (f.sort !== DEFAULT_SORT) sp.set("sort", f.sort);
  if (f.page > 1) sp.set("page", String(f.page));
  const s = sp.toString();
  return s ? `?${s}` : "";
}

/** 지원 금액(원) → '최대 3,000만원' · '최대 1.5억원'. 없으면 null. */
export function amountLabel(won: number | null | undefined): string | null {
  if (won == null || !Number.isFinite(won) || won <= 0) return null;
  if (won >= 100_000_000) {
    const eok = Math.round((won / 100_000_000) * 10) / 10;
    return `최대 ${eok.toLocaleString("ko-KR")}억원`;
  }
  return `최대 ${Math.round(won / 10_000).toLocaleString("ko-KR")}만원`;
}
