"use client";
// 마이페이지 하위 메뉴. 한 페이지에 모두 있던 것을 화면별로 나눴다(2026-12-16 사용자 결정, 팀 검토 전). 운영 메뉴(AdminNav)와 같은 모양
import Link from "next/link";
import { usePathname } from "next/navigation";

export const MY_ITEMS = [
  { href: "/my", label: "내 기업 조건", hash: "my-profile" },
  { href: "/my/docs", label: "필수 서류", hash: "my-docs" },
  { href: "/my/chats", label: "상담 이력", hash: "my-chats" },
  { href: "/my/alerts", label: "마감 알림", hash: "my-alerts" },
  { href: "/my/account", label: "계정", hash: "my-account" },
] as const;

/** 예전 한 페이지 시절 주소(/my#my-saved 등) → 새 주소. 모르는 값이면 null */
export function legacyMyHref(hash: string): string | null {
  const h = hash.replace(/^#/, "");
  if (h === "my-saved") return "/saved"; // 관심 공고는 머리글 메뉴로 옮겼다
  return MY_ITEMS.find((x) => x.hash === h)?.href ?? null;
}

export default function MyNav() {
  const path = usePathname() ?? "";
  const on = (href: string) => (href === "/my" ? path === "/my" : path.startsWith(href));
  return (
    <nav className="admin-nav my-nav" aria-label="마이페이지 메뉴">
      {MY_ITEMS.map((x) => (
        <Link key={x.href} href={x.href} className={on(x.href) ? "on" : undefined} aria-current={on(x.href) ? "page" : undefined}>
          {x.label}
        </Link>
      ))}
    </nav>
  );
}
