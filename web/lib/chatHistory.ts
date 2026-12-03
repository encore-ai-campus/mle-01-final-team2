// 챗봇 상담 이력(2026-12-03 사용자 결정, 팀 검토 전). 대화 한 묶음('새 대화'까지)을 남겨 마이페이지에서 다시 열 수 있게 한다.
// 로그인하면 계정(서버, /api/me/chat-threads → Supabase chat_threads)에 두고 이 브라우저에는 사본만 둔다.
// 로그인하지 않았거나 서버 저장을 못 쓰면(503·연결 실패) 이 기기 브라우저(localStorage)에만 둔다. 저장 실패는 조용히 넘긴다.
import { apiFetch, supabase } from "@/lib/auth";
import { buildTurn, type StoredTurn } from "@/lib/chat";

export type ChatThread = { id: string; updated_at: string; title: string; notice_title?: string; turns: StoredTurn[] };
const KEY = "jiwongak.chat-history.v1"; // 로그인하지 않은 이 기기 이력
const SERVER_KEY = "jiwongak.chat-history.server.v1"; // 로그인 사용자의 서버 이력 사본
const MERGED_KEY = "jiwongak.chat-history.merged.v1"; // 이 기기 이력을 계정에 한 번 올린 사용자
const MAX_THREADS = 10;
const MAX_TURNS = 8;
const MAX_UPLOAD = 850_000; // 서버 상한(90만 자)보다 조금 작게. 넘으면 오래된 턴부터 뺀다

export const HISTORY_EVENT = "jiwongak:chat-history";

type ServerCopy = { user_id: string; threads: ChatThread[] };
let serverUser: string | null = null;
let syncedFor: string | null | undefined;
let syncing: Promise<void> | null = null;
let hooked = false;

const valid = (v: unknown): ChatThread[] =>
  Array.isArray(v) ? (v as ChatThread[]).filter((t) => t && typeof t.id === "string" && Array.isArray(t.turns)) : [];

function readJson<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

function setJson(key: string, value: unknown): boolean {
  try {
    if (value == null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

const loadLocal = () => valid(readJson(KEY));

export const historyMode = (): "server" | "local" => (serverUser ? "server" : "local");

export function loadThreads(): ChatThread[] {
  if (serverUser) {
    const c = readJson<ServerCopy>(SERVER_KEY);
    return c?.user_id === serverUser ? valid(c.threads) : [];
  }
  return loadLocal();
}

function notify() {
  try {
    window.dispatchEvent(new Event(HISTORY_EVENT));
  } catch {
    /* 무시 */
  }
}

function write(threads: ChatThread[]): void {
  let keep = threads.slice(0, MAX_THREADS);
  const user = serverUser;
  // 용량이 넘치면 오래된 대화부터 버린다
  while (keep.length && !(user ? setJson(SERVER_KEY, { user_id: user, threads: keep } satisfies ServerCopy) : setJson(KEY, keep))) keep = keep.slice(0, -1);
  if (!keep.length) setJson(user ? SERVER_KEY : KEY, null);
  notify();
}

function switchToLocal() {
  if (serverUser) setJson(SERVER_KEY, null); // 공용 기기에서 다음 사람에게 보이지 않게 계정 사본을 지운다
  serverUser = null;
  notify();
}

const threadUrl = (id: string) => `/api/me/chat-threads/${encodeURIComponent(id)}`;

function upload(t: ChatThread): Promise<Response | null> {
  let turns = t.turns;
  const body = () => JSON.stringify({ title: t.title, notice_title: t.notice_title ?? null, turns });
  while (turns.length > 1 && body().length > MAX_UPLOAD) turns = turns.slice(1);
  return apiFetch(threadUrl(t.id), { method: "PUT", headers: { "content-type": "application/json" }, body: body() }).catch(() => null);
}

/** 서버가 못 받았을 때: 로그인이 풀렸거나(401) 서버 저장을 못 쓰면(503·연결 실패) 이 기기 저장으로 돌아가 같은 변경을 적용한다 */
function serverFailed(status: number, apply: (cur: ChatThread[]) => ChatThread[]) {
  if (status === 0 || status === 401 || status === 503) {
    switchToLocal();
    write(apply(loadLocal()));
  }
}

type ServerThread = { id: string; title?: string; notice_title?: string | null; turns?: StoredTurn[]; updated_at?: string | null };

async function syncThreads(): Promise<void> {
  const sb = await supabase().catch(() => null);
  const uid = sb ? ((await sb.auth.getSession().catch(() => null))?.data.session?.user?.id ?? null) : null;
  if (uid === syncedFor) return;
  syncedFor = uid;
  if (!uid) return switchToLocal();
  const r = await apiFetch("/api/me/chat-threads").catch(() => null);
  if (!r?.ok) return switchToLocal(); // 401·503(서버 저장 설정 없음)·연결 실패
  const d = (await r.json().catch(() => null)) as { items?: ServerThread[] } | null;
  if (!d?.items) return switchToLocal();
  const threads: ChatThread[] = d.items.map((x) => ({
    id: x.id,
    title: x.title ?? "",
    notice_title: x.notice_title ?? undefined,
    turns: Array.isArray(x.turns) ? x.turns : [],
    updated_at: x.updated_at ?? new Date().toISOString(),
  }));
  const merged = readJson<string[]>(MERGED_KEY) ?? [];
  if (!merged.includes(uid)) {
    // 처음 로그인한 기기: 이 기기 이력을 계정에 올린다. 하나라도 못 올리면 다음에 다시 시도한다
    const have = new Set(threads.map((t) => t.id));
    let ok = true;
    for (const t of loadLocal().filter((x) => !have.has(x.id))) {
      const res = await upload(t);
      if (res?.ok) threads.push(t);
      else ok = false;
    }
    if (ok) setJson(MERGED_KEY, [...merged, uid]);
  }
  threads.sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
  serverUser = uid;
  write(threads);
}

/** 로그인 상태를 보고 계정 이력과 맞춘다. 로그인·로그아웃하면 다시 맞춘다 */
export function ensureHistorySync(): Promise<void> {
  if (!hooked) {
    hooked = true;
    supabase().then((sb) =>
      sb?.auth.onAuthStateChange((event) => {
        if (event === "SIGNED_IN" || event === "SIGNED_OUT") setTimeout(() => void ensureHistorySync(), 0);
      }),
    );
  }
  if (!syncing) syncing = syncThreads().finally(() => (syncing = null));
  return syncing;
}

/** 끝난 턴들을 대화 한 묶음으로 저장한다. 묶음 id는 첫 턴 id */
export function archiveThread(turns: StoredTurn[]): void {
  const done = turns.filter((t) => t.events.length || t.error);
  if (!done.length) return;
  const first = done[0];
  const thread: ChatThread = {
    id: first.id,
    updated_at: new Date().toISOString(),
    title: first.question.slice(0, 80),
    notice_title: done.find((t) => t.noticeTitle)?.noticeTitle?.slice(0, 300),
    turns: done.slice(-MAX_TURNS),
  };
  const apply = (cur: ChatThread[]) => [thread, ...cur.filter((t) => t.id !== thread.id)];
  void ensureHistorySync().then(() => {
    write(apply(loadThreads()));
    if (serverUser) void upload(thread).then((r) => !r?.ok && serverFailed(r?.status ?? 0, apply));
  });
}

export function getThread(id: string): ChatThread | undefined {
  return loadThreads().find((t) => t.id === id);
}

/** 하나(id) 또는 모두(null) 지운다. 로그인 중이면 계정에서도 지운다 */
export function deleteThread(id: string | null): void {
  const apply = (cur: ChatThread[]) => (id == null ? [] : cur.filter((t) => t.id !== id));
  write(apply(loadThreads()));
  if (serverUser)
    apiFetch(id == null ? "/api/me/chat-threads" : threadUrl(id), { method: "DELETE" })
      .then((r) => !r.ok && serverFailed(r.status, apply))
      .catch(() => serverFailed(0, apply));
}

/** 검색용 글: 질문·대상 공고·답변을 한 줄로(소문자) */
export function threadText(t: ChatThread): string {
  const answers = t.turns.map((turn) => buildTurn(turn.events).segments.map((g) => g.text).join(" "));
  return [t.title, t.notice_title ?? "", ...t.turns.map((x) => x.question), ...answers].join(" ").replace(/\s+/g, " ").toLowerCase();
}

/** 대화가 다룬 공고(마지막으로 지정한 공고). 없으면 null */
export function threadNotice(t: ChatThread): { id: string; title: string } | null {
  for (let i = t.turns.length - 1; i >= 0; i--) {
    const x = t.turns[i];
    if (x.noticeId) return { id: x.noticeId, title: x.noticeTitle || t.notice_title || x.noticeId };
  }
  return t.notice_title ? { id: "", title: t.notice_title } : null;
}

/** 목록에 보일 첫 답변 앞부분 */
export function answerPreview(t: ChatThread, chars = 110): string {
  for (const turn of t.turns) {
    const text = buildTurn(turn.events).segments.map((g) => g.text).join(" ").replace(/\[[^\]]*#[^\]]*\]/g, "").replace(/\s+/g, " ").trim();
    if (text) return text.length > chars ? `${text.slice(0, chars)}…` : text;
  }
  return "";
}
