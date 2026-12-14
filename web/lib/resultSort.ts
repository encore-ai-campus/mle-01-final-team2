// 공고찾기(내 조건 판정 결과) 정렬. 결과는 최대 50건이라 화면에서 정렬한다(2026-12-14: 4가지 → 7가지).
// 전체 공고 둘러보기 정렬(lib/noticeQuery.ts SORTS, 서버 정렬)과 같은 7가지·같은 이름을 쓴다. 화면 없이 시험한다(tests/resultSort.test.ts).

export type ResultSort = "relevance" | "deadline" | "closing_last" | "latest" | "amount" | "organization" | "title";

export const RESULT_SORTS: { key: ResultSort; label: string }[] = [
  { key: "relevance", label: "관련도순" },
  { key: "deadline", label: "마감 임박순" },
  { key: "closing_last", label: "마감 늦은순" },
  { key: "latest", label: "최신 등록순" },
  { key: "amount", label: "지원 금액 큰순" },
  { key: "organization", label: "기관명순" },
  { key: "title", label: "공고명순" },
];

export type SortableResult = {
  title?: string | null;
  deadline?: string | null;
  published_at?: string | null;
  application_start?: string | null;
  organization?: string | null;
  support_amount_max?: number | null;
};

// 기관명 앞의 (사)·(재)·(주)·사단법인 같은 법인 형태 표시는 빼고 비교한다(백엔드 api/services/notices.py org_key와 같은 규칙)
const ORG_PREFIX = /^\s*[(（[]\s*(?:사|재|주|유|합|사단법인|재단법인|주식회사)\s*[)）\]]\s*|^\s*[㈜㈔㈕]\s*|^\s*(?:사단법인|재단법인|주식회사)\s+/;
export function orgKey(org: string | null | undefined): string {
  return (org ?? "").replace(ORG_PREFIX, "").trim();
}

const ko = (a: string, b: string) => a.localeCompare(b, "ko");
const day = (r: SortableResult) => (r.published_at ?? r.application_start ?? "").slice(0, 10);

/** 값이 없는 공고는 늘 뒤로 보낸다. 같은 값이면 원래 순서(관련도)를 지킨다(안정 정렬). */
export function sortResults<T extends SortableResult>(rows: T[], sort: ResultSort): T[] {
  const last = <K>(get: (r: T) => K | null | undefined, cmp: (a: K, b: K) => number) =>
    [...rows].sort((a, b) => {
      const x = get(a), y = get(b);
      const nx = x == null || x === "", ny = y == null || y === "";
      if (nx || ny) return nx === ny ? 0 : nx ? 1 : -1;
      return cmp(x as K, y as K);
    });
  switch (sort) {
    case "deadline":
      return last((r) => r.deadline, ko);
    case "closing_last":
      return last((r) => r.deadline, (a, b) => ko(b, a));
    case "latest":
      return last((r) => day(r), (a, b) => ko(b, a));
    case "amount":
      return last((r) => r.support_amount_max, (a, b) => b - a);
    case "organization":
      return last((r) => orgKey(r.organization), ko);
    case "title":
      return last((r) => r.title, ko);
    default:
      return rows;
  }
}
