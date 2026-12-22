"use client";
// 공통 틀(layout: 머리글·바닥글·챗봇)까지 깨졌을 때의 마지막 화면(2026-12-22). layout을 대신하므로 html·body를 직접 둔다.
// 다른 컴포넌트가 원인일 수 있어 아무것도 가져다 쓰지 않는다. 오류 내용은 보이지 않는다.
import "./globals.css";

export default function GlobalError() {
  return (
    <html lang="ko">
      <body>
        <title>지원각</title>
        <main className="not-found" role="alert">
          <h1>지원각을 열지 못했어요</h1>
          <p className="muted">일시적인 문제일 수 있습니다. 다시 시도해도 같으면 잠시 뒤에 열어 주세요.</p>
          <div className="row">
            <button type="button" className="primary" onClick={() => window.location.reload()}>
              다시 시도
            </button>
            <a href="/" className="btn">
              홈으로
            </a>
          </div>
        </main>
      </body>
    </html>
  );
}
