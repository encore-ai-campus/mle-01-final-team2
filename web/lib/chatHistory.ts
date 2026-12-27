// 챗봇 상담 이력(2026-12-03 사용자 결정, 팀 검토 전). 대화 한 묶음('새 대화'까지)을 남겨 마이페이지에서 다시 열 수 있게 한다.
// 로그인하면 계정(서버, /api/me/chat-threads → Supabase chat_threads)에 두고 이 브라우저에는 사본만 둔다.
// 로그인하지 않았으면 이 기기 브라우저(localStorage)에만 둔다. 저장 실패는 조용히 넘긴다.
// 공용 기기에서 남의 이력이 섞이지 않게(2026-12-04 수정):
//   - 로그인 전(익명) 이력은 이 기기에서 처음 로그인한 계정 한 곳에만 올리고 익명 저장소를 비운다. 두 번째 계정에는 올리지 않는다.
//   - 로그인 사용자의 대화는 익명 저장소에 쓰지 않는다. 서버 저장을 못 하면(503·401·연결 실패) 그 사용자 ID의 대기열에 두고,
//     같은 사용자가 다음에 서버와 맞출 때 다시 올린다. 다른 사용자에게는 보이지도 올라가지도 않는다.
//   - 로그아웃하면 바로 계정 사본을 지우고 익명 이력만 보인다.
import { apiFetch, authUnavailable, storedUserId, supabase } from "@/lib/auth";
import { answerTokens, buildTurn, type StoredTurn } from "@/lib/chat";

export type ChatThread = { id: string; updated_at: string; title: string; notice_title?: string; turns: StoredTurn[] };
const KEY = "jiwongak.chat-history.v1"; // 로그인하지 않은 이 기기 이력
const SERVER_KEY = "jiwongak.chat-history.server.v1"; // 로그인 사용자의 서버 이력 사본
const PENDING_KEY = "jiwongak.chat-history.pending.v1"; // 사용자 ID별 서버에 못 올린 대화 {uid: ChatThread[]}
const CLAIMED_KEY = "jiwongak.chat-history.claimed.v1"; // 이 기기 익명 이력을 이미 어떤 계정이 가져갔는지(한 번만)
const MERGED_KEY = "jiwongak.chat-history.merged.v1"; // 예전 방식(계정마다 올림) 기록. 있으면 이미 가져간 것으로 본다
const MAX_THREADS = 10;
const MAX_TURNS = 8;
const MAX_UPLOAD = 850_000; // 서버 상한(90만 자)보다 조금 작게. 넘으면 오래된 턴부터 뺀다

export const HISTORY_EVENT = "jiwongak:chat-history";

type ServerCopy = { user_id: string; threads: ChatThread[] };
let serverUser: string | null = null; // 서버 이력을 보여 주는 사용자
let offlineUser: string | null = null; // 로그인했지만 서버 저장을 못 쓰는 사용자(그 사용자 대기열을 보여 준다)
let syncedFor: string | null | undefined;
let syncing: Promise<void> | null = null;
let hooked = false;
let authEpoch = 0; // 로그인·로그아웃마다 늘린다. 맞추는 도중 바뀌면 그 결과를 버린다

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

function pendingMap(): Record<string, ChatThread[]> {
  const m = readJson<Record<string, unknown>>(PENDING_KEY);
  return m && typeof m === "object" && !Array.isArray(m) ? Object.fromEntries(Object.entries(m).map(([k, v]) => [k, valid(v)])) : {};
}

/** 그 사용자 대기열(서버에 아직 못 올린 대화) */
export const loadPending = (uid: string): ChatThread[] => pendingMap()[uid] ?? [];

function setPending(uid: string, threads: ChatThread[]): boolean {
  const m = pendingMap();
  if (threads.length) m[uid] = threads.slice(0, MAX_THREADS);
  else delete m[uid];
  return setJson(PENDING_KEY, Object.keys(m).length ? m : null);
}

/** 서버에 올라간 대화를 대기열에서 뺀다. 그 사이 더 새로 고친 대화(updated_at이 다름)는 남긴다 */
function dropPending(uid: string, done: Map<string, string>): void {
  const cur = loadPending(uid);
  const left = cur.filter((t) => done.get(t.id) !== t.updated_at);
  if (left.length !== cur.length) setPending(uid, left);
}

export const historyMode = (): "server" | "local" => (serverUser ? "server" : "local");

export function loadThreads(): ChatThread[] {
  if (serverUser) {
    const c = readJson<ServerCopy>(SERVER_KEY);
    return c?.user_id === serverUser ? valid(c.threads) : [];
  }
  if (offlineUser) return loadPending(offlineUser);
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
  const offline = offlineUser;
  // 로그인 사용자 대화는 그 사용자 자리(서버 사본·대기열)에만 쓴다. 익명 저장소(KEY)에는 쓰지 않는다
  const put = (v: ChatThread[]) =>
    user ? setJson(SERVER_KEY, { user_id: user, threads: v } satisfies ServerCopy) : offline ? setPending(offline, v) : setJson(KEY, v);
  // 용량이 넘치면 오래된 대화부터 버린다
  while (keep.length && !put(keep)) keep = keep.slice(0, -1);
  if (!keep.length) {
    if (user) setJson(SERVER_KEY, null);
    else if (offline) setPending(offline, []);
    else setJson(KEY, null);
  }
  notify();
}

/** 로그인하지 않은 상태로: 계정 사본을 지우고(공용 기기에서 다음 사람에게 보이지 않게) 익명 이력을 보여 준다 */
function toAnonymous() {
  setJson(SERVER_KEY, null);
  serverUser = null;
  offlineUser = null;
  notify();
}

/** 로그인했지만 서버 저장을 못 쓸 때: 계정 사본을 지우고 그 사용자 대기열만 보여 준다. 다음 맞추기에서 다시 시도한다 */
function toOffline(uid: string) {
  setJson(SERVER_KEY, null);
  serverUser = null;
  offlineUser = uid;
  syncedFor = undefined;
  notify();
}

/** API 장애로 로그인 여부를 모를 때: 이 브라우저에 로그인 기록이나 계정 사본이 있으면 그 사용자 자리에 쓴다.
 * 익명 저장소에 쓰면 공용 기기에서 로그아웃한 뒤에도 보인다 */
function keepOwner() {
  if (serverUser || offlineUser) return;
  const copy = readJson<ServerCopy>(SERVER_KEY)?.user_id;
  const owner = storedUserId() ?? copy;
  if (!owner) return;
  if (copy === owner) serverUser = owner;
  else offlineUser = owner;
  notify();
}

/** 이 기기 익명 이력을 처음 로그인한 계정(uid)의 대기열로 옮기고 익명 저장소를 비운다. 기기마다 한 번만 */
function claimLocal(uid: string): void {
  if (readJson<unknown>(CLAIMED_KEY) != null) return;
  const old = readJson<unknown>(MERGED_KEY);
  if (Array.isArray(old) && old.length) {
    // 예전 방식으로 이미 어떤 계정에 올렸다: 다른 계정에 다시 올리지 않는다
    setJson(CLAIMED_KEY, { at: new Date().toISOString() });
    setJson(MERGED_KEY, null);
    return;
  }
  const local = loadLocal();
  if (local.length) {
    const queued = loadPending(uid);
    const have = new Set(queued.map((t) => t.id));
    const merged = [...queued, ...local.filter((t) => !have.has(t.id))].sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
    if (!setPending(uid, merged)) return; // 옮기지 못하면 익명 이력을 그대로 두고 다음에 다시
  }
  setJson(CLAIMED_KEY, { at: new Date().toISOString() });
  setJson(KEY, null);
  setJson(MERGED_KEY, null);
}

const threadUrl = (id: string) => `/api/me/chat-threads/${encodeURIComponent(id)}`;

function upload(t: ChatThread): Promise<Response | null> {
  let turns = t.turns;
  const body = () => JSON.stringify({ title: t.title, notice_title: t.notice_title ?? null, turns });
  while (turns.length > 1 && body().length > MAX_UPLOAD) turns = turns.slice(1);
  return apiFetch(threadUrl(t.id), { method: "PUT", headers: { "content-type": "application/json" }, body: body() }).catch(() => null);
}

/** 서버가 못 받았을 때: 같은 변경을 그 사용자(uid) 대기열에 적용해 다음 맞추기에서 다시 올린다.
 * 로그인이 풀렸거나(401) 서버 저장을 못 쓰면(503·연결 실패) 그 사용자 대기열 보기로 바꾼다. 익명 저장소에는 쓰지 않는다 */
function serverFailed(status: number, uid: string, apply: (cur: ChatThread[]) => ChatThread[]) {
  // 403: 상담 이력 저장(선택)에 동의하지 않았거나 필수 동의 전이다. 계정에는 못 올리고 이 브라우저의 그 사용자 자리에만 둔다
  if (!(status === 0 || status === 401 || status === 403 || status >= 500)) return;
  setPending(uid, apply(loadPending(uid)));
  if (serverUser === uid && (status === 0 || status === 401 || status === 503)) toOffline(uid);
  else notify();
}

type ServerThread = { id: string; title?: string; notice_title?: string | null; turns?: StoredTurn[]; updated_at?: string | null };

async function syncThreads(): Promise<void> {
  const epoch = authEpoch;
  const sb = await supabase().catch(() => null);
  const uid = sb ? ((await sb.auth.getSession().catch(() => null))?.data.session?.user?.id ?? null) : null;
  if (!sb && authUnavailable()) return keepOwner(); // 로그인 여부를 모른다: 계정 이력을 치우지 않고 다음에 다시
  if (epoch !== authEpoch || uid === syncedFor) return;
  if (!uid) {
    syncedFor = null;
    return toAnonymous();
  }
  claimLocal(uid);
  if (serverUser !== uid) toOffline(uid); // 서버 이력을 받기 전에도 다른 사람 사본은 보이지 않게
  const r = await apiFetch("/api/me/chat-threads").catch(() => null);
  const d = r?.ok ? ((await r.json().catch(() => null)) as { items?: ServerThread[] } | null) : null;
  if (epoch !== authEpoch) return;
  if (!d?.items) return toOffline(uid); // 401·503(서버 저장 설정 없음)·연결 실패: 다음 맞추기에서 다시
  const byId = new Map<string, ChatThread>(
    d.items.map((x) => [
      x.id,
      {
        id: x.id,
        title: x.title ?? "",
        notice_title: x.notice_title ?? undefined,
        turns: Array.isArray(x.turns) ? x.turns : [],
        updated_at: x.updated_at ?? new Date().toISOString(),
      },
    ]),
  );
  // 이 사용자 대기열(처음 로그인 때 옮긴 익명 이력·못 올린 대화)을 올린다. 못 올린 것은 남겨 다음에 다시
  const done = new Map<string, string>();
  for (const t of loadPending(uid)) {
    const have = byId.get(t.id);
    if (have && have.updated_at >= t.updated_at) {
      done.set(t.id, t.updated_at); // 서버 것이 같거나 더 새롭다
      continue;
    }
    const res = await upload(t);
    if (epoch !== authEpoch) return;
    if (res?.ok) done.set(t.id, t.updated_at);
    byId.set(t.id, t); // 못 올린 것도 이 사용자 화면에는 보인다
  }
  dropPending(uid, done);
  serverUser = uid;
  offlineUser = null;
  syncedFor = uid;
  write([...byId.values()].sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1)));
}

function onAuthChange(event: string, uid: string | null) {
  if (event === "SIGNED_OUT") {
    authEpoch++;
    syncedFor = undefined;
    toAnonymous(); // 맞추기를 기다리지 않고 바로 이전 사용자 이력을 치운다
  } else if (event === "SIGNED_IN") {
    if (uid != null && uid === syncedFor) return; // 같은 사용자(탭 전환 때 다시 오는 SIGNED_IN)
    authEpoch++;
  } else return;
  // 진행 중인 맞추기가 끝난 뒤 새 로그인 상태로 다시 맞춘다(콜백 안에서 getSession을 부르지 않게 setTimeout)
  setTimeout(() => void (syncing ?? Promise.resolve()).then(() => ensureHistorySync()), 0);
}

/** 로그인 상태를 보고 계정 이력과 맞춘다. 로그인·로그아웃하면 다시 맞춘다 */
export function ensureHistorySync(): Promise<void> {
  if (!hooked) {
    hooked = true;
    supabase().then((sb) => {
      if (!sb) return void (hooked = false); // 로그인 설정을 못 읽었다: 다음에 다시 연결한다
      sb.auth.onAuthStateChange((event, session) => onAuthChange(event, session?.user?.id ?? null));
    });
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
    const uid = serverUser;
    if (uid)
      void upload(thread).then((r) => (r?.ok ? dropPending(uid, new Map([[thread.id, thread.updated_at]])) : serverFailed(r?.status ?? 0, uid, apply)));
  });
}

export function getThread(id: string): ChatThread | undefined {
  return loadThreads().find((t) => t.id === id);
}

/** 하나(id) 또는 모두(null) 지운다. 로그인 중이면 계정에서도 지운다 */
export function deleteThread(id: string | null): void {
  const apply = (cur: ChatThread[]) => (id == null ? [] : cur.filter((t) => t.id !== id));
  write(apply(loadThreads()));
  const uid = serverUser;
  if (uid) {
    if (loadPending(uid).length) setPending(uid, apply(loadPending(uid))); // 지운 대화가 다음 맞추기에서 되살아나지 않게
    apiFetch(id == null ? "/api/me/chat-threads" : threadUrl(id), { method: "DELETE" })
      .then((r) => !r.ok && serverFailed(r.status, uid, apply))
      .catch(() => serverFailed(0, uid, apply));
  }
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
const NO_IDS: ReadonlySet<string> = new Set();

export function answerPreview(t: ChatThread, chars = 110): string {
  for (const turn of t.turns) {
    // 답변 화면과 같은 규칙으로 마크다운(**·목록·제목)과 인용 표시를 걷어 낸 글만 쓴다(2026-12-05 운영 시험)
    const raw = buildTurn(turn.events).segments.map((g) => g.text).join(" ");
    const text = answerTokens(raw, NO_IDS)
      .map((k) => (k.kind === "text" || k.kind === "strong" ? k.text : ""))
      .join("")
      .replace(/\s*•\s*/g, " · ")
      .replace(/\s+/g, " ")
      .replace(/^·\s*/, "")
      .trim();
    if (text) return text.length > chars ? `${text.slice(0, chars)}…` : text;
  }
  return "";
}
