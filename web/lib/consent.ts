// 서비스 이용 동의(WBS F1.3, SCR-00-1). 로그인한 사용자에게 처음 한 번 묻는다. 판정과 저장은 서버(/api/me/consents)가 한다.
// 이 브라우저에는 '이 사용자가 이 판에 동의했다'는 표시만 두어 화면을 옮길 때마다 다시 묻지 않는다. 표시가 틀려도 서버가 403으로 막는다.
import { apiFetch } from "@/lib/auth";


/** 안내 글의 판. 필수 동의 글(아래 REQUIRED, /terms, /privacy)의 뜻이 바뀌면 api/dependencies/consent.py와 함께 올린다. 그러면 모두 다시 동의한다 */
export const CONSENT_VERSION = "2026-12-27";
/** 저장 기능이 동의가 없다고 막혔을 때 apiFetch가 알리는 사건(lib/auth.ts) */
export const CONSENT_EVENT = "jiwongak:consent-required";
const KEY = "jiwongak.consent.v1";

export type Consents = {
  required: boolean;
  current_version: string;
  agreed_version: string | null;
  terms: boolean;
  privacy: boolean;
  store_conditions: boolean;
  store_conversations: boolean;
  store_documents: boolean;
};

// 동의 전에도 열어 두는 화면: 안내·처리방침을 읽고, 메일을 끄고, 탈퇴할 수 있어야 한다
const OPEN_PATHS = ["/terms", "/privacy", "/unsubscribe", "/my/account"];
export const consentExempt = (path: string) => OPEN_PATHS.some((p) => path === p || path.startsWith(`${p}/`));

export function rememberedConsent(uid: string): boolean {
  try {
    const v = JSON.parse(window.localStorage.getItem(KEY) ?? "null") as { uid?: string; version?: string } | null;
    return v?.uid === uid && v.version === CONSENT_VERSION;
  } catch {
    return false;
  }
}

export function rememberConsent(uid: string | null): void {
  try {
    if (uid) window.localStorage.setItem(KEY, JSON.stringify({ uid, version: CONSENT_VERSION }));
    else window.localStorage.removeItem(KEY);
  } catch {
    /* 저장소를 못 쓰면 다음 화면에서 서버에 다시 묻는다 */
  }
}

/** 내 동의 상태. 서버가 답하지 못하거나(장애) 서버 저장을 쓰지 않는 환경(개발용 사용자)이면 null: 화면을 막지 않고 서버의 확인에 맡긴다 */
export async function loadConsents(): Promise<Consents | null> {
  const r = await apiFetch("/api/me/consents").catch(() => null);
  if (!r?.ok) return null;
  const d = (await r.json().catch(() => null)) as Consents | null;
  return typeof d?.required === "boolean" ? d : null;
}

/** 필수 두 가지에 동의한다. storeConversations를 주면 상담 이력 저장(선택)도 바꾼다 */
export function saveConsents(storeConversations?: boolean): Promise<Response> {
  return apiFetch("/api/me/consents", {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ terms: true, privacy: true, version: CONSENT_VERSION, ...(storeConversations === undefined ? {} : { store_conversations: storeConversations }) }),
  });
}

