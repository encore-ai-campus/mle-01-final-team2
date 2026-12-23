"use client";
// 로그인(SCR-00, A-01). Supabase Auth: Google(대시보드에서 켜야 함) 또는 이메일 로그인 링크.
// 로그인 링크를 누르면 이 화면으로 돌아오고, supabase-js가 주소의 토큰을 읽어 세션을 만든다.
// 막 로그인했으면 홈(/)으로 보낸다(2026-12-16 사용자 결정, 팀 검토 전). 이미 로그인한 채로 이 화면을 열면(계정·로그아웃) 그대로 둔다.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { loginProviders, signOut, supabase, useAuth } from "@/lib/auth";
import ErrorBanner from "@/components/ErrorBanner";
import { arrivedFromLogin } from "@/lib/loginRedirect";

const PENDING_KEY = "jiwongak.loginPending"; // 이 탭에서 로그인을 시작했다는 표시(Google·로그인 링크)
const AFTER_LOGIN = "/";

function markPending(on: boolean) {
  try {
    if (on) sessionStorage.setItem(PENDING_KEY, "1");
    else sessionStorage.removeItem(PENDING_KEY);
  } catch {
    /* 저장소를 못 쓰면 표시 없이 간다 */
  }
}

export default function LoginPage() {
  const { ready, enabled, session, me, down } = useAuth();
  const router = useRouter();
  const [arrived] = useState(() => {
    if (typeof window === "undefined") return false;
    let pending = false;
    try {
      pending = sessionStorage.getItem(PENDING_KEY) === "1";
    } catch {
      pending = false;
    }
    return arrivedFromLogin(window.location.hash, window.location.search, pending);
  });
  useEffect(() => {
    if (!ready || !enabled) return;
    if (session && arrived) {
      markPending(false);
      router.replace(AFTER_LOGIN);
    } else if (!session && !/access_token=|error=/.test(window.location.hash)) {
      markPending(false); // 로그인하지 않고 돌아왔으면(취소 등) 표시를 지운다
    }
  }, [ready, enabled, session, arrived, router]);
  const [email, setEmail] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const back = typeof window === "undefined" ? "" : `${window.location.origin}/login`;

  const google = async () => {
    const sb = await supabase();
    if (!sb) return;
    markPending(true);
    const { error } = await sb.auth.signInWithOAuth({ provider: "google", options: { redirectTo: back } });
    if (error) setMsg(error.message.includes("not enabled") ? "Google 로그인이 아직 켜져 있지 않습니다. 이메일 로그인을 쓰세요." : error.message);
  };

  const magic = async (e: React.FormEvent) => {
    e.preventDefault();
    const sb = await supabase();
    if (!sb || !email.trim()) return;
    setBusy(true);
    markPending(true); // 같은 탭에서 링크를 열면 홈으로 간다. 다른 탭이면 주소의 토큰으로 안다
    const { error } = await sb.auth.signInWithOtp({ email: email.trim(), options: { emailRedirectTo: back } });
    setBusy(false);
    setMsg(error ? error.message : "로그인 링크를 보냈습니다. 메일의 링크를 이 브라우저에서 여세요.");
  };

  // 공용 데모 계정용 비밀번호 로그인(2026-12-02 사용자 결정, 팀 검토 전). 계정은 Supabase 대시보드에서만 만든다(가입 화면 없음)
  const [pwEmail, setPwEmail] = useState("");
  const [password, setPassword] = useState("");
  const withPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    const sb = await supabase();
    if (!sb || !pwEmail.trim() || !password) return;
    setBusy(true);
    const { error } = await sb.auth.signInWithPassword({ email: pwEmail.trim(), password });
    setBusy(false);
    setPassword("");
    setMsg(error ? (error.message.includes("Invalid login") ? "이메일 또는 비밀번호가 맞지 않습니다." : error.message) : "");
    if (!error) router.replace(AFTER_LOGIN);
  };

  return (
    <main className="login-page">
      <div className="login-brand">
        <span className="logo-mark" aria-hidden="true">
          각
        </span>
        <h1>지원각 로그인</h1>
        <p>우리 회사 조건으로 지원사업 자격을 확인하세요.</p>
      </div>
      {!ready && <div className="muted">확인 중…</div>}
      {down && <ErrorBanner onRetry={() => window.location.reload()}>서비스 서버에 연결하지 못해 지금은 로그인할 수 없습니다. 잠시 뒤 다시 시도해 주세요.</ErrorBanner>}
      {ready && !enabled && !down && (
        <div className="banner">로그인 설정이 없습니다(API의 SUPABASE_URL·SUPABASE_KEY). 로컬 개발에서는 로그인 없이 개발용 사용자로 동작합니다.</div>
      )}
      {ready && enabled && session && (
        <section className="panel">
          <div>
            <strong>{me?.email ?? session.user.email}</strong> 로 로그인했습니다. 역할: {me ? (me.role === "admin" ? "관리자" : me.role === "reviewer" ? "검수자" : "사용자") : "확인 실패"}
          </div>
          {(me?.role === "admin" || me?.role === "reviewer") && (
            <div className="row">
              <Link href="/admin/reviews">요건 검수 큐</Link>
              {me.role === "admin" && <Link href="/admin">시스템 상태</Link>}
            </div>
          )}
          <div className="row">
            <button type="button" onClick={() => signOut()}>
              로그아웃
            </button>
          </div>
        </section>
      )}
      {ready && enabled && !session && (
        <section className="panel login-card">
          {loginProviders().includes("google") ? (
            <button type="button" className="primary" onClick={google}>
              Google로 로그인
            </button>
          ) : (
            <div className="muted">Google 로그인은 아직 꺼져 있습니다(Supabase 대시보드에서 켜야 함). 이메일 로그인 링크를 쓰세요.</div>
          )}
          <form onSubmit={magic} className="row">
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="이메일" aria-label="이메일" required />
            <button type="submit" disabled={busy}>
              로그인 링크 받기
            </button>
          </form>
          <details style={{ marginTop: 8 }}>
            <summary>데모 계정(이메일·비밀번호)으로 로그인</summary>
            <form onSubmit={withPassword} className="row">
              <input type="email" value={pwEmail} onChange={(e) => setPwEmail(e.target.value)} placeholder="이메일" aria-label="데모 계정 이메일" autoComplete="username" required />
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="비밀번호" aria-label="비밀번호" autoComplete="current-password" required />
              <button type="submit" disabled={busy}>
                로그인
              </button>
            </form>
          </details>
        </section>
      )}
      {msg && <div className="banner">{msg}</div>}
      <section className="panel">
        <h2>이용 전에</h2>
        <ul>
          <li>판정 결과는 참고용입니다. 신청 가능 여부의 최종 확인은 공고 원문과 주관기관이 합니다.</li>
          <li>공고 찾기와 조건별 검증은 로그인 없이 쓸 수 있습니다. 로그인하면 관심 공고·필수 서류·상담 이력을 계정에 보관하고 마감 알림을 받을 수 있습니다.</li>
          <li>사업자등록번호·주민등록번호·연락처 같은 식별 정보는 받지 않습니다. 입력하면 보내기 전에 막습니다.</li>
          <li>입력한 기업 조건은 서버에 저장하지 않습니다. &lsquo;이 기기에 저장&rsquo;을 누르면 이 브라우저에만 남습니다.</li>
        </ul>
      </section>
    </main>
  );
}
