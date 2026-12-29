"use client";
// 마이페이지(/my/*): 로그인 확인과 하위 메뉴를 모든 화면이 같이 쓴다.
// 화면: 내 기업 조건(/my) · 관심 공고 · 필수 서류 · 상담 이력 · 메일 알림 · 계정(2026-12-16 한 페이지를 나눔, 팀 검토 전)
import Link from "next/link";
import type { ReactNode } from "react";

import MyNav from "@/components/MyNav";
import { DeadlineReminder } from "@/components/NoticeBits";
import StatusScreen, { StatusActions } from "@/components/StatusScreen";
import { useAuth } from "@/lib/auth";
import { useSaved } from "@/lib/local";

export default function MyLayout({ children }: { children: ReactNode }) {
  const { ready, enabled, session, me, down } = useAuth();
  const { saved } = useSaved();
  // 마이페이지는 로그인한 사람만 쓴다(2026-12-15 사용자 결정). 로컬 개발용 사용자(APP_DEV_AUTH)는 화면 점검을 위해 들여보낸다
  const signedIn = (enabled && !!session) || !!me?.dev;
  if (!ready) {
    return (
      <main className="my-page">
        <h1>마이페이지</h1>
        <div className="muted">확인 중…</div>
      </main>
    );
  }
  if (down) {
    return (
      <main className="my-page">
        <h1>마이페이지</h1>
        <StatusScreen
          code="SERVICE_DEGRADED"
          detail="로그인 상태를 확인하지 못했습니다. 계정에 저장한 정보가 지워진 것은 아닙니다."
          action={<StatusActions items={[{ label: "다시 시도", onClick: () => window.location.reload() }, { label: "홈으로", href: "/" }]} />}
        />
      </main>
    );
  }
  if (!signedIn) {
    return (
      <main className="my-page">
        <h1>마이페이지</h1>
        <section className="panel login-gate">
          <h2 style={{ marginTop: 0 }}>로그인하면 쓸 수 있어요</h2>
          <ul>
            <li>내 기업 조건을 계정에 저장해 다른 기기에서도 바로 찾기</li>
            <li>관심 공고 모아 보기, 마감·새 공고 메일 알림과 받은 메일 이력</li>
            <li>사업자등록증 같은 자주 내는 서류 보관</li>
            <li>챗봇 상담 이력 다시 보기</li>
          </ul>
          {saved.length > 0 && <div className="muted">이 기기에서 별표한 관심 공고 {saved.length}건은 로그인하면 계정으로 옮겨집니다.</div>}
          <div className="row">
            <Link href="/login" className="btn primary">
              로그인
            </Link>
            <Link href="/find" className="btn">
              공고 찾기 화면 보기
            </Link>
          </div>
        </section>
      </main>
    );
  }
  return (
    <main className="my-page">
      <h1>마이페이지</h1>
      <MyNav />
      <DeadlineReminder />
      {children}
    </main>
  );
}
