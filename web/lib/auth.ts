"use client";
// 로그인(A-01). Supabase Auth 세션은 브라우저에 두고, 우리 API를 부를 때 액세스 토큰을 Authorization 헤더로 붙인다.
// Supabase 주소·공개 키는 API(GET /api/auth/config)에서 받는다. 비밀 키는 브라우저로 오지 않는다.
// 역할(user/reviewer/admin)은 서버가 허용 목록으로 정한다(GET /api/me). 화면의 역할 표시는 안내일 뿐 권한이 아니다.
import { createClient, type Session, type SupabaseClient } from "@supabase/supabase-js";
import { useEffect, useState } from "react";

import { claimProfile, clearProfile } from "@/lib/profile";

type AuthConfig = { enabled: boolean; url: string | null; publishable_key: string | null; providers: string[] };
export type Me = { user_id: string; role: "user" | "reviewer" | "admin"; dev: boolean; email: string | null };

let clientPromise: Promise<SupabaseClient | null> | null = null;
let providerList: string[] = [];
// 로그인 설정을 읽지 못한 시각(API 장애). 0이면 정상. 이때 로그인 여부는 '모름'이지 '로그아웃'이 아니다(2026-12-22)
let failedAt = 0;
const RECHECK_MS = 2_000; // 실패 직후 여러 화면 조각이 저마다 다시 기다리지 않게 잠깐은 다시 묻지 않는다
const AUTH_BACK = "jiwongak:auth-back";
/** API에 닿지 않아 로그인 여부를 모르는 상태인지 */
export const authUnavailable = () => failedAt > 0;
/** 로그인 설정을 못 읽어도 이 브라우저에 남은 Supabase 로그인 기록(sb-<프로젝트>-auth-token, 로그아웃하면 지워진다)에서 사용자 ID만 읽는다.
 *  화면에 보일 것과 저장할 자리를 고르는 데만 쓴다. 권한 확인은 늘 서버가 한다 */
export function storedUserId(): string | null {
  try {
    const ls = window.localStorage;
    const key = Object.keys(ls).find((k) => /^sb-.+-auth-token$/.test(k));
    const id = key ? (JSON.parse(ls.getItem(key) ?? "null") as { user?: { id?: unknown } } | null)?.user?.id : null;
    return typeof id === "string" ? id : null;
  } catch {
    return null;
  }
}

/** Supabase에서 켜 둔 로그인 방법(email, google 등). supabase()를 부른 뒤에 채워진다. */
export const loginProviders = () => providerList;

export function supabase(): Promise<SupabaseClient | null> {
  if (failedAt && Date.now() - failedAt < RECHECK_MS) return Promise.resolve(null);
  if (!clientPromise) {
    clientPromise = fetch("/api/auth/config")
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status)); // null로 담아 두면 API가 돌아와도 로그아웃된 것처럼 남는다
        return r.json() as Promise<AuthConfig>;
      })
      .then((c) => {
        providerList = c?.providers ?? [];
        if (failedAt) {
          failedAt = 0;
          if (typeof window !== "undefined") setTimeout(() => window.dispatchEvent(new Event(AUTH_BACK)), 0); // 머리글 등 떠 있는 화면이 로그인 상태를 다시 읽게
        }
        return c;
      })
      .then((c) => (c?.enabled && c.url && c.publishable_key ? createClient(c.url, c.publishable_key, { auth: { flowType: "implicit", detectSessionInUrl: true, persistSession: true } }) : null))
      .catch(() => {
        clientPromise = null; // 다음 호출에서 다시 시도
        failedAt = Date.now();
        return null;
      });
  }
  return clientPromise;
}

export async function accessToken(): Promise<string | null> {
  const sb = await supabase();
  if (!sb) return null;
  const { data } = await sb.auth.getSession(); // 만료가 가까우면 supabase-js가 갱신한다
  return data.session?.access_token ?? null;
}

/** 우리 API(/api/...)를 부를 때 쓰는 fetch. 로그인했으면 토큰을 붙인다. */
export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const token = await accessToken();
  // 토큰 없이 부르면 로그인한 사람에게 '로그인이 필요합니다'가 뜬다
  if (authUnavailable()) return Response.json({ error: { code: "SERVICE_DEGRADED", message: "서비스 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요." } }, { status: 502 });
  if (!token) return fetch(input, init);
  const headers = new Headers(init.headers);
  headers.set("authorization", `Bearer ${token}`);
  const r = await fetch(input, { ...init, headers });
  if (r.status === 403 && typeof window !== "undefined") {
    // 필수 동의 전이라 막혔으면 동의 창을 띄운다(components/ConsentGate.tsx의 CONSENT_EVENT와 같은 이름)
    const d = (await r.clone().json().catch(() => null)) as { detail?: { error?: { code?: string } } } | null;
    if (d?.detail?.error?.code === "CONSENT_REQUIRED") window.dispatchEvent(new Event("jiwongak:consent-required"));
  }
  return r;
}

// 같은 토큰의 /api/me는 한 번만 부른다. 화면 조각마다 useAuth를 써서 마이페이지 한 번에 6번 가던 문제(2026-12-05 운영 시험).
// 실패(null)는 담아 두지 않아 다음에 다시 부른다. 토큰이 바뀌면(로그인·갱신·로그아웃) 새로 부른다.
let meCache: { token: string; p: Promise<Me | null> } | null = null;
function loadMe(token: string, headers: Record<string, string>): Promise<Me | null> {
  if (meCache && meCache.token === token) return meCache.p;
  const p = fetch("/api/me", { headers })
    .then((r) => (r.ok ? (r.json() as Promise<Me>) : null))
    .catch(() => null)
    .then((me) => {
      if (me === null && meCache?.p === p) meCache = null;
      return me;
    });
  meCache = { token, p };
  return p;
}

type AuthState = { ready: boolean; enabled: boolean; session: Session | null; me: Me | null; down: boolean };

/** 현재 세션과 서버가 본 사용자(역할). 로그인·로그아웃하면 다시 읽는다. down이면 API 장애로 로그인 여부를 모른다(API가 돌아오면 다시 읽는다). */
export function useAuth(): AuthState {
  const [state, setState] = useState<AuthState>({ ready: false, enabled: false, session: null, me: null, down: false });
  const [round, setRound] = useState(0);
  useEffect(() => {
    const back = () => setRound((n) => n + 1);
    window.addEventListener(AUTH_BACK, back);
    return () => window.removeEventListener(AUTH_BACK, back);
  }, []);
  useEffect(() => {
    let alive = true;
    let unsub: (() => void) | undefined;
    const load = async (session: Session | null, enabled: boolean) => {
      if (session) claimProfile(session.user.id);
      const headers: Record<string, string> = session ? { authorization: `Bearer ${session.access_token}` } : {};
      const me = await loadMe(session?.access_token ?? "", headers);
      if (alive) setState({ ready: true, enabled, session, me, down: false });
    };
    supabase().then(async (sb) => {
      if (!sb && authUnavailable()) {
        if (alive) setState({ ready: true, enabled: false, session: null, me: null, down: true });
        return;
      }
      if (!sb) return load(null, false);
      const { data } = await sb.auth.getSession();
      await load(data.session, true);
      const { data: sub } = sb.auth.onAuthStateChange((event, session) => {
        if (event === "SIGNED_IN" || event === "SIGNED_OUT" || event === "USER_UPDATED") load(session, true);
      });
      unsub = () => sub.subscription.unsubscribe();
    });
    return () => {
      alive = false;
      unsub?.();
    };
  }, [round]);
  return state;
}

export async function signOut(): Promise<void> {
  const sb = await supabase();
  await sb?.auth.signOut();
  clearProfile();
}
