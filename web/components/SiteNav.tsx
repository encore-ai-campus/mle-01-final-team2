"use client";
// 머리글 메뉴: 지금 보고 있는 메뉴를 표시만 한다(링크·주소는 그대로). 2026-12-08 화면 정비
import Link from "next/link";
import { usePathname } from "next/navigation";

// 마이페이지·운영은 오른쪽 계정 메뉴로 옮겼다(2026-12-15). 운영은 관리자에게만 보인다
// 관심 공고·AI 상담을 머리글에 올렸다(2026-12-16 사용자 결정, 팀 검토 전)
const MENU = [
  { href: "/find", label: "공고 찾기", match: (p: string) => p.startsWith("/find") || p.startsWith("/notices") },
  { href: "/saved", label: "관심 공고", match: (p: string) => p.startsWith("/saved") || p.startsWith("/apply") },
  { href: "/calendar", label: "캘린더", match: (p: string) => p.startsWith("/calendar") }, // 2026-12-29 멘토링
  { href: "/chat", label: "AI 상담", match: (p: string) => p.startsWith("/chat") },
];

export default function SiteNav() {
  const pathname = usePathname() ?? "";
  return (
    <>
      {MENU.map((m) => {
        const on = m.match(pathname);
        return (
          <Link key={m.href} href={m.href} className={on ? "on" : undefined} aria-current={on ? "page" : undefined}>
            {m.label}
          </Link>
        );
      })}
    </>
  );
}
