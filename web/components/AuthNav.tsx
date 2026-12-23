"use client";
// 머리글 오른쪽 계정 메뉴. 역할 표시는 서버(/api/me)가 정한 값이다.
// 2026-12-15 화면 정리: 마이페이지·운영을 주 메뉴에서 빼고, 로그인하면 프로필 단추를 눌러 여는 메뉴에 모았다.
// 로그인 전에는 로그인 단추만 둔다(마이페이지는 로그인한 사람만 쓴다, 2026-12-15 사용자 결정).
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { signOut, useAuth } from "@/lib/auth";

export default function AuthNav() {
  const { ready, enabled, session, me, down } = useAuth();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const pathname = usePathname();

  // 다른 곳을 누르거나 Esc, 화면을 옮기면 닫는다
  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!ready) return <span className="nav-right nav-placeholder" aria-hidden="true" />;
  // API 장애로 로그인 여부를 모른다: 로그아웃된 것처럼 '로그인'을 보이지 않는다
  if (down)
    return (
      <div className="nav-right nav-account">
        <button type="button" className="nav-retry" onClick={() => window.location.reload()} title="서비스 서버에 연결하지 못해 로그인 상태를 확인하지 못했습니다">
          다시 연결
        </button>
      </div>
    );
  const admin = me?.role === "admin";
  const staff = admin ? "관리자" : me?.role === "reviewer" ? "검수자" : "";
  const signedIn = enabled && !!session;
  // 개발용 사용자(로컬 APP_DEV_AUTH)도 메뉴를 쓸 수 있게 한다
  if (!signedIn && !me?.dev) {
    return (
      <div className="nav-right nav-account">
        <Link href="/login" className="btn primary nav-login">
          로그인
        </Link>
      </div>
    );
  }
  const email = session?.user.email ?? (me?.dev ? "개발용 사용자" : "내 계정");
  const initial = (email.trim()[0] ?? "나").toUpperCase();
  return (
    <div className="nav-right nav-account" ref={box}>
      <button type="button" className="profile-btn" aria-label={`계정 메뉴: ${email}${staff ? ` (${staff})` : ""}`} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className="avatar" aria-hidden="true">
          {initial}
        </span>
        <span className="nav-long">{email}</span>
        {staff && <span className="role-chip">{staff}</span>}
        <span className="caret" aria-hidden="true">
          ▾
        </span>
      </button>
      {open && (
        <div className="profile-menu" role="menu" aria-label="계정 메뉴">
          <div className="profile-menu-head">
            <strong>{email}</strong>
            <span className="muted">{staff ? `${staff} 계정` : me?.dev ? "로컬 개발용" : "기업 사용자"}</span>
          </div>
          <Link role="menuitem" href="/my">
            마이페이지
          </Link>
          <Link role="menuitem" href="/my">
            내 기업 조건
          </Link>
          <Link role="menuitem" href="/saved">
            관심 공고
          </Link>
          <Link role="menuitem" href="/my/docs">
            필수 서류
          </Link>
          {staff && (
            <>
              <hr />
              <Link role="menuitem" href={admin ? "/admin" : "/admin/reviews"}>
                {admin ? "운영" : "검수"}
              </Link>
            </>
          )}
          <hr />
          {signedIn ? (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                void signOut();
              }}
            >
              로그아웃
            </button>
          ) : (
            <Link role="menuitem" href="/login">
              로그인
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
