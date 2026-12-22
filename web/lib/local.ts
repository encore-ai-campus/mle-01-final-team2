"use client";
// 이 기기 브라우저(localStorage)에 두는 편의 기능: 관심 공고(★), 마지막 방문 시각(새 공고 표시), 저장 조건.
// 사용자 결정(2026-12-01, 팀 검토 전): 서버로 보내지 않는다. 저장소를 못 쓰면(사생활 보호 창 등) 조용히 건너뛴다.
// 사용자 결정(2026-12-02, 팀 검토 전): 관심 공고만은 로그인하면 서버에 둔다(아래 "관심 공고"). 방문 시각·저장 조건은 그대로 이 기기에만.
import { useCallback, useEffect, useState } from "react";

import { apiFetch, authUnavailable, supabase } from "@/lib/auth";

import type { ProfileForm } from "@/lib/profile";
import { EMPTY_PROFILE } from "@/lib/profile";

const SAVED_KEY = "jiwongak.saved.v1";
const VISIT_KEY = "jiwongak.lastVisit.v1";
const BASELINE_KEY = "jiwongak.visitBaseline.v1"; // sessionStorage: 이번 방문에서 '새 공고'를 가르는 기준 시각
const COND_KEY = "jiwongak.savedProfile.v1";
const EVENT = "jiwongak:saved";

function read<T>(store: () => Storage, key: string): T | null {
  try {
    const raw = store().getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}
function write(store: () => Storage, key: string, v: unknown): boolean {
  try {
    if (v == null) store().removeItem(key);
    else store().setItem(key, JSON.stringify(v));
    return true;
  } catch {
    return false;
  }
}
const ls = () => window.localStorage;
const ss = () => window.sessionStorage;

/* ---------- 관심 공고 ---------- */
// 사용자 결정(2026-12-02, 팀 검토 전): 로그인하면 관심 공고를 서버(/api/me/saved-notices, Supabase saved_notices)에 둔다.
// 로그아웃 상태이거나 서버가 401·503 등으로 못 받으면 예전처럼 이 기기 브라우저에만 둔다.
// 처음 로그인하면 브라우저에 있던 관심 공고를 한 번 서버로 올린다(사용자 ID별로 한 번).
// 서버 목록의 사본(제목·마감일 포함)은 화면을 빨리 그리려고 브라우저에 두고, 로그아웃하면 지운다.
export type SavedNotice = {
  notice_id: string;
  title: string;
  deadline: string | null;
  source: string | null;
  organization?: string | null;
  saved_at: string;
  stage?: string; // 신청 단계(서버 저장일 때만 채운다. 브라우저 저장은 lib/applyStage가 따로 둔다)
  memo?: string;
};
type ServerCopy = { user_id: string; items: SavedNotice[] };
type ServerItem = {
  notice_id: string;
  saved_at: string | null;
  title: string | null;
  deadline: string | null;
  source: string | null;
  organization: string | null;
  stage?: string | null;
  memo?: string | null;
};

const SERVER_KEY = "jiwongak.savedServer.v1"; // 로그인 사용자의 서버 목록 사본
const MERGED_KEY = "jiwongak.savedMerged.v1"; // 브라우저 목록을 이미 서버로 올린 사용자 ID들

let serverUser: string | null = null; // 서버 저장을 쓰는 로그인 사용자. null이면 브라우저 저장
let syncedFor: string | null | undefined; // 마지막으로 맞춘 사용자(undefined = 아직 안 맞춤)
let syncing: Promise<void> | null = null;
let authHooked = false;

const validList = (v: unknown): SavedNotice[] =>
  Array.isArray(v) ? v.filter((x): x is SavedNotice => !!x && typeof (x as SavedNotice).notice_id === "string") : [];

function loadLocal(): SavedNotice[] {
  return validList(read<SavedNotice[]>(ls, SAVED_KEY));
}

export function loadSaved(): SavedNotice[] {
  if (serverUser) {
    const c = read<ServerCopy>(ls, SERVER_KEY);
    if (c?.user_id === serverUser) return validList(c.items);
  }
  return loadLocal();
}

/** 지금 관심 공고를 어디에 두는지: server(내 계정) / local(이 기기 브라우저) */
export const savedMode = (): "server" | "local" => (serverUser ? "server" : "local");

function notify() {
  try {
    window.dispatchEvent(new Event(EVENT));
  } catch {
    /* 다른 컴포넌트에 알리지 못해도 저장은 됐다 */
  }
}

function storeSaved(list: SavedNotice[]) {
  if (serverUser) write(ls, SERVER_KEY, { user_id: serverUser, items: list } satisfies ServerCopy);
  else write(ls, SAVED_KEY, list);
  notify();
}

const savedUrl = (id: string) => `/api/me/saved-notices/${encodeURIComponent(id)}`;

async function currentUserId(): Promise<string | null> {
  const sb = await supabase();
  if (!sb) return null;
  const { data } = await sb.auth.getSession();
  return data.session?.user?.id ?? null;
}

function switchToLocal() {
  if (serverUser) write(ls, SERVER_KEY, null);
  serverUser = null;
  notify();
}

/** API 장애: 지난 사본을 그대로 보이고 다음에 다시 맞춘다. 브라우저 저장으로 바꾸면 목록이 사라진 것처럼 보이고 그동안 넣은 공고가 계정에 안 올라간다 */
function keepCopy(uid?: string) {
  syncedFor = undefined;
  const owner = read<ServerCopy>(ls, SERVER_KEY)?.user_id;
  if (owner && (!uid || uid === owner)) serverUser = owner;
  notify();
}

/** 서버 목록 → 화면 목록. 서버가 비워 둔 칸(제목 등)은 이미 아는 값(known)으로 채운다 */
function fromItems(rows: ServerItem[], known: SavedNotice[]): SavedNotice[] {
  const byId = new Map(known.map((x) => [x.notice_id, x]));
  return rows.map((x) => ({
    notice_id: x.notice_id,
    title: x.title ?? byId.get(x.notice_id)?.title ?? x.notice_id,
    deadline: x.deadline ?? byId.get(x.notice_id)?.deadline ?? null,
    source: x.source ?? byId.get(x.notice_id)?.source ?? null,
    organization: x.organization ?? byId.get(x.notice_id)?.organization ?? null,
    saved_at: x.saved_at ?? new Date().toISOString(),
    stage: x.stage ?? "saved",
    memo: x.memo ?? "",
  }));
}

/** 로그인 사용자의 서버 목록을 읽어 사본을 만든다. 처음이면 브라우저 목록을 먼저 올린다 */
async function syncSaved(): Promise<void> {
  const uid = await currentUserId().catch(() => null);
  if (!uid && authUnavailable()) return keepCopy(); // 로그인 여부를 모른다: 로그아웃하면 사본을 지우므로 사본이 있으면 로그인한 사람이다
  if (uid === syncedFor) return;
  syncedFor = uid;
  if (!uid) return switchToLocal();
  const r = await apiFetch("/api/me/saved-notices").catch(() => null);
  if (!r || r.status === 502 || r.status === 504) return keepCopy(uid);
  if (!r.ok) return switchToLocal(); // 401·503(서버 저장 설정 없음): 브라우저 저장
  const d = (await r.json().catch(() => null)) as { items?: ServerItem[] } | null;
  if (!d?.items) return switchToLocal();
  const local = loadLocal();
  const have = new Set(d.items.map((x) => x.notice_id));
  const items = fromItems(d.items, local);
  const merged = read<string[]>(ls, MERGED_KEY) ?? [];
  if (!merged.includes(uid)) {
    let ok = true;
    for (const n of local.filter((x) => !have.has(x.notice_id))) {
      const res = await apiFetch(savedUrl(n.notice_id), { method: "PUT" }).catch(() => null);
      if (res?.ok) items.push(n);
      else ok = false;
    }
    if (ok) write(ls, MERGED_KEY, [...merged, uid]); // 하나라도 못 올렸으면 다음에 다시 시도한다
  }
  write(ls, SERVER_KEY, { user_id: uid, items } satisfies ServerCopy);
  serverUser = uid;
  notify();
}

function ensureSync(): Promise<void> {
  if (!authHooked) {
    authHooked = true;
    supabase().then((sb) => {
      if (!sb) return void (authHooked = false); // 로그인 설정을 못 읽었다: 다음에 다시 연결한다
      sb.auth.onAuthStateChange((event) => {
        if (event === "SIGNED_IN" || event === "SIGNED_OUT") setTimeout(() => void ensureSync(), 0); // 콜백 안에서 세션을 다시 읽지 않게 미룬다
      });
    });
  }
  if (!syncing) syncing = syncSaved().finally(() => (syncing = null));
  return syncing;
}

/** 서버가 못 받았을 때. 로그인이 풀렸거나(401) 서버 저장을 못 쓰면(503) 브라우저 저장으로 돌아가 같은 변경을 적용한다 */
function serverFailed(status: number, before: SavedNotice[], apply: (cur: SavedNotice[]) => SavedNotice[]) {
  if (status === 401 || status === 503) {
    switchToLocal();
    storeSaved(apply(loadLocal()));
  } else storeSaved(before); // 그 밖(상한 초과 등): 되돌린다
}

const UNKNOWN_SAVE = "저장됐는지 확인하지 못했습니다. 잠시 뒤 화면을 새로 고쳐 확인해 주세요.";

/** 저장 결과를 모를 때(504): 다시 보내지 않고 서버 목록을 읽어 화면을 실제 상태에 맞춘다. 읽지 못하면 false */
async function recheckSaved(): Promise<boolean> {
  const uid = serverUser;
  const r = await apiFetch("/api/me/saved-notices").catch(() => null);
  const d = r?.ok ? ((await r.json().catch(() => null)) as { items?: ServerItem[] } | null) : null;
  if (!d?.items || !uid || serverUser !== uid) return false;
  storeSaved(fromItems(d.items, loadSaved()));
  return true;
}

/** 서버 저장일 때 관심 공고의 신청 단계·메모를 바꾼다(2026-12-16). 화면은 먼저 바꾸고, 서버가 못 받으면 되돌린다.
 *  서버 저장이 아니면 false(브라우저 저장은 lib/applyStage가 맡는다). 저장됐는지 모르면 null */
export async function patchSavedOnServer(id: string, patch: { stage?: string; memo?: string }): Promise<boolean | null> {
  if (!serverUser) return false;
  const before = loadSaved();
  if (!before.some((x) => x.notice_id === id)) return false;
  storeSaved(before.map((x) => (x.notice_id === id ? { ...x, ...patch } : x)));
  const res = await apiFetch(savedUrl(id), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  }).catch(() => null);
  if (res?.ok) return true;
  if (!res || res.status === 504) {
    if (!(await recheckSaved())) return null;
    const now = loadSaved().find((x) => x.notice_id === id);
    return !!now && (patch.stage === undefined || (now.stage ?? "saved") === patch.stage) && (patch.memo === undefined || (now.memo ?? "") === patch.memo);
  }
  storeSaved(before);
  return false;
}

/** 관심 공고 목록과 토글. 같은 화면의 다른 별 버튼·배너도 함께 바뀐다(창 사이에는 storage 이벤트) */
export function useSaved() {
  const [saved, setSaved] = useState<SavedNotice[]>([]);
  const [mode, setMode] = useState<"server" | "local">("local");
  useEffect(() => {
    const sync = () => {
      setSaved(loadSaved());
      setMode(savedMode());
    };
    sync();
    window.addEventListener(EVENT, sync);
    window.addEventListener("storage", sync);
    void ensureSync();
    return () => {
      window.removeEventListener(EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  const isSaved = useCallback((id: string) => saved.some((x) => x.notice_id === id), [saved]);
  const toggle = useCallback((n: Omit<SavedNotice, "saved_at">) => {
    const cur = loadSaved();
    const on = cur.some((x) => x.notice_id === n.notice_id);
    const apply = (list: SavedNotice[]) =>
      on ? list.filter((x) => x.notice_id !== n.notice_id) : [...list.filter((x) => x.notice_id !== n.notice_id), { ...n, saved_at: new Date().toISOString() }];
    storeSaved(apply(cur));
    if (!serverUser) return Promise.resolve();
    // 서버에 반영될 때까지 기다릴 수 있게 약속을 돌려준다(예: 넣은 뒤 바로 단계를 바꿀 때)
    return apiFetch(savedUrl(n.notice_id), { method: on ? "DELETE" : "PUT" })
      .catch(() => null)
      .then((r) => {
        if (!r || r.status === 504) return recheckSaved().then((ok) => void (ok || window.alert(UNKNOWN_SAVE)));
        if (!r.ok) serverFailed(r.status, cur, apply);
        if (r.status === 502) window.alert("서버에 연결하지 못해 관심 공고를 바꾸지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
      });
  }, []);
  return { saved, isSaved, toggle, mode };
}

/* ---------- 새 공고(마지막 방문 뒤) ---------- */
/**
 * 이번 방문의 기준 시각. 탭을 처음 열 때 지난 방문 시각을 기준으로 잡고 마지막 방문을 지금으로 바꾼다.
 * 같은 탭에서 화면을 옮겨 다녀도 기준은 그대로다. 처음 온 사람은 기준이 없어 '새 공고'를 표시하지 않는다.
 */
export function useVisitBaseline(): number | null {
  const [base, setBase] = useState<number | null>(null);
  useEffect(() => {
    const known = read<{ t: number | null }>(ss, BASELINE_KEY);
    if (known) {
      setBase(known.t);
      return;
    }
    const prev = read<number>(ls, VISIT_KEY);
    const t = typeof prev === "number" ? prev : null;
    write(ss, BASELINE_KEY, { t });
    write(ls, VISIT_KEY, Date.now());
    setBase(t);
  }, []);
  return base;
}

/** 공고 시각(게시 → 접수 시작 → 수집 순)이 기준 뒤면 새 공고 */
export function isNewSince(base: number | null, ...times: (string | null | undefined)[]): boolean {
  if (base == null) return false;
  const t = times.find((x) => x);
  if (!t) return false;
  const ms = Date.parse(t);
  return Number.isFinite(ms) && ms > base;
}

/* ---------- 저장 조건(이 기기에만) ---------- */
export type SavedCondition = { form: ProfileForm; saved_at: string };

export function loadCondition(): SavedCondition | null {
  const v = read<SavedCondition>(ls, COND_KEY);
  return v?.form ? { form: { ...EMPTY_PROFILE, ...v.form }, saved_at: v.saved_at } : null;
}
export const saveCondition = (form: ProfileForm) => write(ls, COND_KEY, { form, saved_at: new Date().toISOString() });
export const clearCondition = () => write(ls, COND_KEY, null);
