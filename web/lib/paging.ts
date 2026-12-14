// 페이지 번호 방식(이전·다음·번호, 주소 ?page=)에 쓰는 순수 함수. 화면 없이 시험한다(tests/paging.test.ts).

export type PageItem = number | "gap";

/** 전체 쪽 수. total이 0이어도 1쪽. */
export function pageCount(total: number, size: number): number {
  if (!Number.isFinite(total) || total <= 0 || size <= 0) return 1;
  return Math.ceil(total / size);
}

/** 주소의 page 값을 1..pages 안의 정수로. 숫자가 아니면 1. pages를 모르면 위쪽은 자르지 않는다. */
export function clampPage(raw: string | number | null | undefined, pages?: number): number {
  const n = typeof raw === "number" ? raw : Number.parseInt(String(raw ?? ""), 10);
  if (!Number.isFinite(n) || n < 1) return 1;
  const p = Math.floor(n);
  return pages != null && pages >= 1 ? Math.min(p, pages) : p;
}

/**
 * 보일 쪽 번호. 처음·끝은 늘 보이고, 지금 쪽 양옆 `sibling`개씩, 그 사이가 2쪽 이상 비면 "gap"(…).
 * 예: (6, 20) → [1, gap, 5, 6, 7, gap, 20]. 항목 수가 쪽 수에 따라 크게 흔들리지 않게 가장자리에서는 한쪽을 더 보인다.
 */
export function pageItems(current: number, pages: number, sibling = 1): PageItem[] {
  if (pages <= 1) return [1];
  const cur = Math.min(Math.max(1, current), pages);
  const slots = sibling * 2 + 5; // 처음·끝·gap 2개·가운데
  if (pages <= slots) return Array.from({ length: pages }, (_, i) => i + 1);
  let lo = Math.max(2, cur - sibling);
  let hi = Math.min(pages - 1, cur + sibling);
  const span = sibling * 2 + 2; // 가장자리면 가운데를 넓혀 개수를 맞춘다
  if (cur - sibling <= 3) {
    lo = 2;
    hi = 1 + span;
  } else if (cur + sibling >= pages - 2) {
    hi = pages - 1;
    lo = pages - span;
  }
  const out: PageItem[] = [1];
  if (lo > 2) out.push("gap");
  for (let i = lo; i <= hi; i++) out.push(i);
  if (hi < pages - 1) out.push("gap");
  out.push(pages);
  return out;
}

/** 지금 주소에 page를 넣은(1쪽이면 뺀) 검색 문자열. 다른 파라미터는 그대로. */
export function withPage(search: string, page: number): string {
  const sp = new URLSearchParams(search);
  if (page <= 1) sp.delete("page");
  else sp.set("page", String(page));
  const s = sp.toString();
  return s ? `?${s}` : "";
}
