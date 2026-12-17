"use client";

import { useEffect, useState } from "react";

/** 긴 목록에서 맨 위로 한 번에 올라가는 버튼(2026-12-17 사용자 결정). 어느 정도 내려야 보인다. 챗봇 버튼 바로 위에 둔다 */
export default function ScrollTopButton({ after = 600 }: { after?: number }) {
  const [show, setShow] = useState(false);
  useEffect(() => {
    const onScroll = () => setShow(window.scrollY > after);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [after]);
  if (!show) return null;
  return (
    <button
      type="button"
      className="scroll-top"
      aria-label="맨 위로"
      title="맨 위로"
      onClick={() => {
        const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" });
      }}
    >
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 19V5M5 12l7-7 7 7" />
      </svg>
    </button>
  );
}
