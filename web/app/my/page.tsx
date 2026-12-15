"use client";
// 마이페이지(/my): 계정, 내 기업 조건, 필수 서류, 관심 공고, 챗봇 상담 이력, 마감 메일 알림 설정을 한곳에 둔다(2026-12-03 사용자 결정, 팀 검토 전).
// 관심 공고는 예전 '공고 목록 > ★ 관심 공고' 탭에 있던 것을 옮겼다.
import Link from "next/link";

import AlertSettings from "@/components/AlertSettings";
import ChatHistory from "@/components/ChatHistory";
import DeleteAccount from "@/components/DeleteAccount";
import MyDocuments from "@/components/MyDocuments";
import MyProfile from "@/components/MyProfile";
import { DeadlineReminder } from "@/components/NoticeBits";
import SavedNotices from "@/components/SavedNotices";
import { useAuth } from "@/lib/auth";
import { useSaved } from "@/lib/local";

export default function MyPage() {
  const { ready, enabled, session, me } = useAuth();
  const { saved } = useSaved();
  return (
    <main className="my-page">
      <h1>마이페이지</h1>
      <nav className="my-jump" aria-label="마이페이지 바로가기">
        <a href="#my-profile">내 기업 조건</a>
        <a href="#my-docs">필수 서류</a>
        <a href="#my-saved">관심 공고 {saved.length > 0 && <span className="h-count">{saved.length}</span>}</a>
        <a href="#my-chats">상담 이력</a>
        <a href="#my-alerts">마감 알림</a>
      </nav>
      <section className="panel">
        <h2 style={{ marginTop: 0 }}>계정</h2>
        {!ready ? (
          <div className="muted">확인 중…</div>
        ) : enabled && session ? (
          <div>
            {session.user.email ?? "로그인됨"}
            {me?.role === "admin" ? " (관리자)" : ""} · <Link href="/login">계정·로그아웃</Link>
          </div>
        ) : (
          <div className="muted">
            로그인하지 않았습니다. 관심 공고는 이 기기에만 저장됩니다. <Link href="/login">로그인</Link>하면 다른 기기에서도 보입니다.
          </div>
        )}
      </section>

      <DeadlineReminder />

      <h2 id="my-profile">내 기업 조건</h2>
      <MyProfile />

      <h2 id="my-docs">필수 서류</h2>
      <MyDocuments />

      <h2 id="my-saved">관심 공고 <span className="h-count">{saved.length}</span></h2>
      <SavedNotices />

      <h2 id="my-chats">상담 이력</h2>
      <ChatHistory />

      <h2 id="my-alerts">마감 알림</h2>
      <AlertSettings />

      {enabled && session && !me?.dev && (
        <>
          <h2>회원 탈퇴</h2>
          <DeleteAccount />
        </>
      )}
    </main>
  );
}
