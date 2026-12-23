"use client";
// 계정: 로그인한 이메일, 로그아웃 이동, 회원 탈퇴
import Link from "next/link";

import DeleteAccount from "@/components/DeleteAccount";
import { useAuth } from "@/lib/auth";

export default function MyAccountPage() {
  const { enabled, session, me } = useAuth();
  const real = enabled && !!session && !me?.dev;
  return (
    <>
      <h2>계정</h2>
      <section className="panel">
        {real ? (
          <div>
            {session?.user.email ?? "로그인됨"}
            {me?.role === "admin" ? " (관리자)" : me?.role === "reviewer" ? " (검수자)" : ""} · <Link href="/login">계정·로그아웃</Link>
          </div>
        ) : (
          <div className="muted">로컬 개발용 사용자입니다(실제 로그인 아님). 관심 공고는 이 기기에만 저장됩니다.</div>
        )}
      </section>
      {real && (
        <>
          <h2>회원 탈퇴</h2>
          <DeleteAccount />
        </>
      )}
    </>
  );
}
