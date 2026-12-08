"use client";
// 머리글 메뉴: 지금 보고 있는 메뉴를 표시만 한다(링크·주소는 그대로). 2026-12-08 화면 정비
import Link from "next/link";
import { usePathname } from "next/navigation";

const MENU = [
  { href: "/find", label: "공고 찾기", match: (p: string) => p.startsWith("/find") || p.startsWith("/notices") },
  { href: "/my", label: "마이페이지", match: (p: string) => p.startsWith("/my") },
  { href: "/admin", label: "운영", match: (p: string) => p.startsWith("/admin") },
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
