"use client";
// 페이지 번호 막대: 이전 · 1 … 4 5 6 … 20 · 다음. 지금 쪽은 aria-current="page". 번호 계산은 lib/paging.ts(시험 있음).
import { pageItems } from "@/lib/paging";

type Props = { page: number; pages: number; onChange: (page: number) => void; disabled?: boolean; label?: string };

export default function Pager({ page, pages, onChange, disabled = false, label = "쪽 이동" }: Props) {
  if (pages <= 1) return null;
  const items = pageItems(page, pages);
  return (
    <nav className="pager" aria-label={label}>
      <button type="button" className="pager-step" onClick={() => onChange(page - 1)} disabled={disabled || page <= 1} aria-label="이전 쪽">
        ‹ <span className="pager-word">이전</span>
      </button>
      <ol className="pager-nums">
        {items.map((it, i) =>
          it === "gap" ? (
            <li key={`gap-${i}`} className="pager-gap" aria-hidden="true">
              …
            </li>
          ) : (
            <li key={it}>
              <button
                type="button"
                className={it === page ? "on" : ""}
                aria-current={it === page ? "page" : undefined}
                aria-label={`${it}쪽`}
                disabled={disabled && it !== page}
                onClick={() => it !== page && onChange(it)}
              >
                {it}
              </button>
            </li>
          ),
        )}
      </ol>
      <button type="button" className="pager-step" onClick={() => onChange(page + 1)} disabled={disabled || page >= pages} aria-label="다음 쪽">
        <span className="pager-word">다음</span> ›
      </button>
    </nav>
  );
}
