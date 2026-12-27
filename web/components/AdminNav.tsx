"use client";
// 운영 화면 하위 메뉴(운영 현황·모니터링·요건 검수 큐·공고 변경·오류 제보·감사 로그). 페이지마다 흩어져 있던 이동 링크를 한 줄로 모은다(2026-12-03 사용자 결정, 팀 검토 전).
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useAuth } from "@/lib/auth";

const ITEMS = [
  { href: "/admin", label: "운영 현황", admin: true },
  { href: "/admin/monitoring", label: "모니터링", admin: true },
  { href: "/admin/reviews", label: "요건 검수 큐" },
  { href: "/admin/changes", label: "공고 변경" },
  { href: "/admin/reports", label: "오류 제보" },
  { href: "/admin/audit", label: "감사 로그", admin: true },
];

export default function AdminNav() {
  const path = usePathname() ?? "";
  const { me } = useAuth();
  // 검수자에게는 쓸 수 있는 메뉴만 보인다. 권한은 서버가 확인한다
  const items = me?.role === "reviewer" ? ITEMS.filter((x) => !x.admin) : ITEMS;
  const on = (href: string) => (href === "/admin" ? path === "/admin" : path.startsWith(href));
  return (
    <nav className="admin-nav" aria-label="운영 메뉴">
      {items.map((x) => (
        <Link key={x.href} href={x.href} className={on(x.href) ? "on" : undefined} aria-current={on(x.href) ? "page" : undefined}>
          {x.label}
        </Link>
      ))}
    </nav>
  );
}
