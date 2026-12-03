"use client";
// 운영 화면 하위 메뉴(운영 현황·모니터링·요건 검수 큐·오류 제보). 페이지마다 흩어져 있던 이동 링크를 한 줄로 모은다(2026-12-03 사용자 결정, 팀 검토 전).
import Link from "next/link";
import { usePathname } from "next/navigation";

const ITEMS = [
  { href: "/admin", label: "운영 현황" },
  { href: "/admin/monitoring", label: "모니터링" },
  { href: "/admin/reviews", label: "요건 검수 큐" },
  { href: "/admin/reports", label: "오류 제보" },
];

export default function AdminNav() {
  const path = usePathname() ?? "";
  const on = (href: string) => (href === "/admin" ? path === "/admin" : path.startsWith(href));
  return (
    <nav className="admin-nav" aria-label="운영 메뉴">
      {ITEMS.map((x) => (
        <Link key={x.href} href={x.href} className={on(x.href) ? "on" : undefined} aria-current={on(x.href) ? "page" : undefined}>
          {x.label}
        </Link>
      ))}
    </nav>
  );
}
