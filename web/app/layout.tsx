import type { Metadata } from "next";
import Link from "next/link";

import AuthNav from "@/components/AuthNav";
import ChatWidget from "@/components/ChatWidget";
import ConsentGate from "@/components/ConsentGate";
import MetaFooter from "@/components/MetaFooter";
import SiteNav from "@/components/SiteNav";
import "./globals.css";

export const metadata: Metadata = { title: "지원각", description: "정부 지원사업 신청 자격 확인(참고용)" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <head>
        {/* 글꼴 Pretendard(OFL). 불러오지 못하면 시스템 글꼴로 보인다 */}
        <link
          rel="stylesheet"
          crossOrigin="anonymous"
          href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css"
        />
      </head>
      <body>
        <header className="site-head">
          <nav aria-label="주 메뉴">
            <Link href="/" className="brand" aria-label="지원각 홈">
              <span className="logo-mark" aria-hidden="true">
                각
              </span>
              지원각
            </Link>
            <SiteNav />
            <AuthNav />
          </nav>
        </header>
        {children}
        <MetaFooter />
        <ChatWidget />
        <ConsentGate />
      </body>
    </html>
  );
}
