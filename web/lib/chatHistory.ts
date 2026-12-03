// 챗봇 상담 이력(2026-12-03 사용자 결정, 팀 검토 전). 대화 한 묶음('새 대화'까지)을 이 기기 브라우저(localStorage)에 남겨
// 마이페이지에서 다시 열 수 있게 한다. 서버(Supabase)에 두려면 표가 필요해 팀 결정 뒤로 미룬다. 저장 실패는 조용히 넘긴다.
import { buildTurn, type StoredTurn } from "@/lib/chat";

export type ChatThread = { id: string; updated_at: string; title: string; notice_title?: string; turns: StoredTurn[] };
const KEY = "jiwongak.chat-history.v1";
const MAX_THREADS = 10;
const MAX_TURNS = 8;

export const HISTORY_EVENT = "jiwongak:chat-history";

export function loadThreads(): ChatThread[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    const v = raw ? JSON.parse(raw) : [];
    return Array.isArray(v) ? (v as ChatThread[]).filter((t) => t && typeof t.id === "string" && Array.isArray(t.turns)) : [];
  } catch {
    return [];
  }
}

function write(threads: ChatThread[]): void {
  let keep = threads.slice(0, MAX_THREADS);
  // 용량이 넘치면 오래된 대화부터 버린다
  while (keep.length) {
    try {
      window.localStorage.setItem(KEY, JSON.stringify(keep));
      break;
    } catch {
      keep = keep.slice(0, -1);
    }
  }
  if (!keep.length) {
    try {
      window.localStorage.removeItem(KEY);
    } catch {
      /* 무시 */
    }
  }
  try {
    window.dispatchEvent(new Event(HISTORY_EVENT));
  } catch {
    /* 무시 */
  }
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
    notice_title: done.find((t) => t.noticeTitle)?.noticeTitle,
    turns: done.slice(-MAX_TURNS),
  };
  write([thread, ...loadThreads().filter((t) => t.id !== thread.id)]);
}

export function getThread(id: string): ChatThread | undefined {
  return loadThreads().find((t) => t.id === id);
}

export function deleteThread(id: string | null): void {
  write(id == null ? [] : loadThreads().filter((t) => t.id !== id));
}

/** 목록에 보일 첫 답변 앞부분 */
export function answerPreview(t: ChatThread, chars = 110): string {
  for (const turn of t.turns) {
    const text = buildTurn(turn.events).segments.map((g) => g.text).join(" ").replace(/\[[^\]]*#[^\]]*\]/g, "").replace(/\s+/g, " ").trim();
    if (text) return text.length > chars ? `${text.slice(0, chars)}…` : text;
  }
  return "";
}
