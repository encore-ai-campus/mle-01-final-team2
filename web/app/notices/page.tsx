// 예전 '공고 목록' 주소. 공고 검색은 공고 찾기(/find) 한 곳으로 합쳤다(2026-12-03 사용자 결정, 팀 검토 전): 전체 공고 보기로 보낸다.
// 관심 공고는 마이페이지(/my)로 옮겼다.
import { redirect } from "next/navigation";

export default async function NoticesPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const sp = await searchParams;
  redirect(sp.saved ? "/saved" : "/find?view=all");
}
