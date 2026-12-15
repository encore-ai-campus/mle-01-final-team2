// 없는 주소(2026-12-15): Next 기본 영어 404 대신 우리 말로 갈 곳을 알려 준다
import Link from "next/link";

import Gaki from "@/components/Gaki";

export default function NotFound() {
  return (
    <main className="not-found">
      <Gaki mood="sorry" size={96} />
      <h1>찾는 페이지가 없어요</h1>
      <p className="muted">주소가 바뀌었거나 내려간 공고일 수 있습니다.</p>
      <div className="row">
        <Link href="/find" className="btn primary">
          공고 찾기
        </Link>
        <Link href="/" className="btn">
          처음으로
        </Link>
      </div>
    </main>
  );
}
