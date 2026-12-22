"use client";
// 화면을 그리다 오류가 났을 때(2026-12-22): Next 기본 영어 화면 대신 우리 말로 알리고 갈 곳을 준다. 오류 내용은 보이지 않는다.
import { useRouter } from "next/navigation";
import { startTransition } from "react";

import Gaki from "@/components/Gaki";

export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const router = useRouter();
  // 서버에서 그린 부분도 새로 받아야 풀리는 오류가 있어 refresh와 reset을 같이 한다
  const retry = () =>
    startTransition(() => {
      router.refresh();
      reset();
    });
  return (
    <main className="not-found" role="alert">
      <Gaki mood="sorry" size={96} />
      <h1>화면을 보여 드리지 못했어요</h1>
      <p className="muted">일시적인 문제일 수 있습니다. 다시 시도해도 같으면 잠시 뒤에 열어 주세요.</p>
      <div className="row">
        <button type="button" className="primary" onClick={retry}>
          다시 시도
        </button>
        {/* 화면 상태가 깨졌을 수 있어 Link 대신 새로 불러온다 */}
        <a href="/" className="btn">
          홈으로
        </a>
      </div>
    </main>
  );
}
