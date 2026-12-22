// 불러오기 실패 안내 한 줄과 '다시 시도'. 화면 전체를 새로 고치지 않고 그 부분만 다시 부른다. 2026-12-22.
export default function ErrorBanner({ children, onRetry, busy = false }: { children: React.ReactNode; onRetry: () => void; busy?: boolean }) {
  return (
    <div className="banner" role="alert">
      {children}{" "}
      <button type="button" className="link" onClick={onRetry} disabled={busy}>
        다시 시도
      </button>
    </div>
  );
}
