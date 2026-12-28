// /api/chat 호출과 이벤트 묶기. 홈 대화 패널과 공고 상세(판정·질문)가 같이 쓴다.
import { readSse, type AgentEvent } from "@/lib/sse";
import { errorMessage, s } from "@/lib/labels";
import { apiFetch, supabase } from "@/lib/auth";
import { ownModelOnly } from "@/lib/ownModel";
import { clearProfile, type toApiProfile } from "@/lib/profile";

export type AgentMode = "auto" | "eligibility" | "notice_qa" | "definition";

export type ChatProfile = ReturnType<typeof toApiProfile>; // 공고 찾기와 같은 조건

export type ChatBody = {
  question: string;
  profile: ChatProfile;
  notice_id?: string | null;
  top?: number;
  include_closed?: boolean;
  ask_count?: number;
  agent?: AgentMode;
  history?: HistoryTurn[]; // 최근 3턴(오래된 것부터). 서버도 입력 가드를 다시 건다
  last_notice_ids?: string[]; // 앞 답변이 가리킨 공고. "그 공고"·"거기"를 이 공고로 푼다
};

export type HistoryTurn = { role: "user" | "assistant"; text: string };
export const HISTORY_TURNS = 3; // 사용자·도우미 한 쌍이 1턴
export const HISTORY_TEXT = 500; // 메시지당 글자 수 상한(서버와 같다)
const REF_IDS = 3;

/** 끝난 대화 턴들 → 최근 HISTORY_TURNS턴 이력과 마지막 답이 가리킨 공고 id.
 * 순서: 사용자가 직접 고른 공고(noticeId) → 답변이 인용한 공고 → 판정 카드(판정 순위 그대로, 1위가 먼저).
 * 서버는 첫 id를 "그 공고"로 푸므로 맨 앞이 가장 그럴듯한 공고가 되게 한다. */
export function chatContext(
  turns: { question: string; noticeId?: string; events: AgentEvent[]; running?: boolean }[],
): { history: HistoryTurn[]; last_notice_ids: string[] } {
  const done = turns.filter((t) => !t.running && t.events.length);
  const history: HistoryTurn[] = [];
  let ids: string[] = [];
  for (const t of done.slice(-HISTORY_TURNS)) {
    const v = buildTurn(t.events);
    if (v.done?.outcome === "refused") continue; // 입력 가드에 걸린 턴은 보내지 않는다
    const answer = v.segments.map((g) => g.text).join(" ").replace(/\s+/g, " ").trim();
    history.push({ role: "user", text: t.question.slice(0, HISTORY_TEXT) });
    if (answer) history.push({ role: "assistant", text: answer.slice(0, HISTORY_TEXT) });
    const byChunk = new Map(v.chunks.map((c) => [c.chunk_id, c.notice_id]));
    const cited = [...v.cited].map((c) => byChunk.get(c) || c.split("#")[0]);
    const judged = v.notices.filter((n) => s(n.verdict?.verdict) !== "NOT_ELIGIBLE").map((n) => n.id); // buildTurn이 판정 순위대로 준다
    const found = [...new Set([...(t.noticeId ? [t.noticeId] : []), ...cited, ...judged].filter(Boolean))] as string[];
    if (found.length) ids = found.slice(0, REF_IDS);
  }
  return { history, last_notice_ids: ids };
}

const CUT = "답변을 받는 중에 연결이 끊겼습니다. 이미 받은 내용은 그대로 둡니다. 잠시 뒤 다시 시도해 주세요.";

/** 스트림을 읽어 이벤트마다 onEvent를 부른다. 실패하면 사용자에게 보일 문구를 돌려준다. */
export async function streamChat(body: ChatBody, onEvent: (e: AgentEvent) => void, signal: AbortSignal): Promise<string> {
  try {
    const res = await apiFetch("/api/chat", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ ...body, own_model_only: ownModelOnly() }), // 챗봇과 공고 상세가 모두 이 함수로 보낸다
      signal,
    });
    if (!res.ok) return errorMessage(await res.json().catch(() => null), res.status);
    let finished = false;
    let failed = "";
    for await (const e of readSse(res)) {
      // error는 답변을 끝내지 못했다는 뜻이다(API 예외, 중계의 시간 초과·끊김). 다시 시도 단추가 붙는 오류로 돌려준다
      if (e.type === "error") failed = s(e.message) || "일시적으로 답할 수 없습니다.";
      else onEvent(e);
      if (e.type === "done") finished = true;
    }
    if (failed) return `${failed} 이미 받은 내용은 그대로 둡니다.`;
    return finished ? "" : CUT; // API는 답변 끝에 늘 done을 보낸다. 없으면 중간에 끊긴 것이다
  } catch (e) {
    if (signal.aborted) return "중지했습니다. 이미 받은 판정과 근거는 그대로 둡니다.";
    return CUT;
  }
}

export type NoticeView = {
  id: string;
  rank?: number; // 판정(verdict) 이벤트가 온 순서(0부터) = 판정 순위. 판정이 없으면 비어 있다
  verdict?: AgentEvent;
  requirements: AgentEvent[];
  paths: AgentEvent[];
  definitions: AgentEvent[];
  unparsed: Chunk[]; // 자동으로 해석하지 못한 자격 요건 원문(REQ_UNPARSED). 설명의 [id] 인용이 여기를 가리킨다
};
export type Chunk = {
  chunk_id: string;
  notice_id?: string;
  title?: string;
  section?: string;
  source?: string;
  detail_url?: string;
  score?: number;
  text?: string;
  label?: string;
  agent: string;
  n: number; // 화면 인용 번호(1부터)
};
export type Segment = { agent: string; template: boolean; text: string };
export type AgentStep = { step: number; name: string; started: boolean; ended: boolean; outcome?: string };
export type TurnView = {
  route?: AgentEvent;
  steps: AgentStep[];
  retrievals: AgentEvent[];
  chunks: Chunk[];
  cited: Set<string>;
  notices: NoticeView[];
  definitions: AgentEvent[]; // 공고에 붙지 않은 정의(정의 에이전트)
  graphRows?: AgentEvent; // 그래프 질의 결과 목록(공고 링크·마감일, 2026-12-14)
  segments: Segment[];
  banners: AgentEvent[];
  ask?: AgentEvent;
  done?: AgentEvent;
  usage?: AgentEvent;
};

/** 미해석 요건 원문 청크의 agent 표시. 검색 근거 목록에는 넣지 않고 판정 카드에서 보인다. */
export const UNPARSED = "unparsed";

export function buildTurn(events: AgentEvent[]): TurnView {
  const notices = new Map<string, NoticeView>();
  const get = (id: string) => {
    if (!notices.has(id)) notices.set(id, { id, requirements: [], paths: [], definitions: [], unparsed: [] });
    return notices.get(id)!;
  };
  const steps = new Map<string, AgentStep>();
  const retrievals: AgentEvent[] = [];
  const chunks = new Map<string, Chunk>();
  const cited = new Set<string>();
  const looseDefs: AgentEvent[] = [];
  const segments: Segment[] = [];
  const banners: AgentEvent[] = [];
  const view: Partial<TurnView> = {};
  let verdictSeq = 0;

  for (const e of events) {
    const nid = s(e.notice_id);
    switch (e.type) {
      case "route":
        view.route = e;
        break;
      case "agent": {
        const key = `${s(e.step)}:${s(e.name)}`;
        const st = steps.get(key) ?? { step: Number(e.step) || steps.size + 1, name: s(e.name), started: false, ended: false };
        if (e.status === "start") st.started = true;
        if (e.status === "end") {
          st.ended = true;
          st.outcome = e.outcome == null ? undefined : s(e.outcome);
        }
        steps.set(key, st);
        break;
      }
      case "retrieval":
        retrievals.push(e);
        for (const c of (e.chunks as Omit<Chunk, "agent" | "n">[] | undefined) ?? []) {
          if (c?.chunk_id && !chunks.has(c.chunk_id)) chunks.set(c.chunk_id, { ...c, agent: s(e.agent), n: chunks.size + 1 });
        }
        break;
      case "citation":
        for (const id of (e.chunk_ids as string[] | undefined) ?? []) cited.add(id);
        break;
      case "verdict": {
        const nv = get(nid);
        nv.verdict = e;
        if (nv.rank == null) nv.rank = verdictSeq++;
        for (const u of (e.unparsed_text as Omit<Chunk, "agent" | "n">[] | undefined) ?? []) {
          if (!u?.chunk_id || chunks.has(u.chunk_id)) continue;
          const c: Chunk = { ...u, notice_id: nid, title: s(e.title), agent: UNPARSED, n: chunks.size + 1 };
          chunks.set(u.chunk_id, c);
          nv.unparsed.push(c);
        }
        break;
      }
      case "requirement":
        get(nid).requirements.push(e);
        break;
      case "path":
        get(nid).paths.push(e);
        break;
      case "definition":
        if (nid && (e.text == null || notices.has(nid))) get(nid).definitions.push(e);
        else looseDefs.push(e);
        break;
      case "token": {
        const agent = s(e.agent);
        const template = e.source === "template";
        const last = segments[segments.length - 1];
        if (last && last.agent === agent && last.template === template) last.text += s(e.text);
        else segments.push({ agent, template, text: s(e.text) });
        break;
      }
      case "banner":
      case "error":
        banners.push(e);
        break;
      case "ask":
        view.ask = e;
        break;
      case "usage":
        view.usage = e;
        break;
      case "done":
        view.done = e;
        break;
      case "graph_rows":
        view.graphRows = e;
        break;
    }
  }
  // 판정 없이 정의만 붙은 공고 묶음은 따로 보이는 정의 카드로 돌린다
  const shown: NoticeView[] = [];
  for (const n of notices.values()) {
    if (n.verdict || n.requirements.length) shown.push(n);
    else looseDefs.push(...n.definitions);
  }
  // 정의·경로 이벤트가 판정보다 먼저 와도 카드는 판정 순위대로(판정 없는 카드는 뒤)
  shown.sort((a, b) => (a.rank ?? Infinity) - (b.rank ?? Infinity));
  return {
    ...view,
    steps: [...steps.values()].sort((a, b) => a.step - b.step),
    retrievals,
    chunks: [...chunks.values()],
    cited,
    notices: shown,
    definitions: looseDefs,
    segments,
    banners,
  };
}

/** 답변 문장의 [chunk_id] 표시를 찾는다. chunk_id는 `KS_123#apply_method:0`처럼 #을 품는다. */
// 용어 이름에는 빈칸이 있을 수 있다([def#1인 창조기업]). 못 알아보면 표시가 그대로 보인다(2026-12-28)
export const CITE_RE = /\[\s*(def#[^\[\]]*[^\[\]\s]|[^\[\]\s]+#[^\[\]\s]+)\s*\]/g; // 모델이 괄호 안에 빈칸을 넣어도 인용으로 본다

/** 설명 문장을 화면 조각으로 나눈다(2026-12-05: 실제 시험에서 "?"와 `**` 기호가 그대로 보인 문제).
 * - 검색 근거 구역(chunk_id)과 맞는 [id] → cite(번호 버튼)
 * - [def#용어] → def(용어 정의 카드의 법령 원문을 가리킴)
 * - 그 밖의 [id](판정 조건 id 등 화면에 이을 원문이 없는 것) → 표시하지 않는다(사용자에게 "?"로 보이던 것)
 * - 모델이 섞어 쓰는 마크다운: **굵게** → strong, 문장 사이 "- " 목록 → 줄바꿈 + "• ", 줄머리 "#" 제목 기호는 뺀다 */
export type AnswerToken =
  | { kind: "text"; text: string }
  | { kind: "strong"; text: string }
  | { kind: "cite"; id: string }
  | { kind: "def"; term: string };

const LIST_RE = /(^|\n|[.!?:。)\]]\s)\s*[-*•]\s+(?=\S)/g;
const HEADING_RE = /(^|\n)\s*#{1,6}\s+/g;
const STRONG_RE = /\*\*([^*\n]+?)\*\*/g;

function pushText(out: AnswerToken[], text: string) {
  if (!text) return;
  let last = 0;
  for (const m of text.matchAll(STRONG_RE)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push({ kind: "text", text: text.slice(last, idx) });
    out.push({ kind: "strong", text: m[1] });
    last = idx + m[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
}

/** 모델이 판정·조건 코드(NEEDS_CHECK 등)를 그대로 쓰면 화면 말로 바꾼다(2026-12-05 운영 시험). "확인 필요(NEEDS_CHECK)"처럼 겹치면 하나만 남긴다 */
const CODE_LABEL: Record<string, string> = {
  NOT_ELIGIBLE: "조건 미충족", ELIGIBLE: "조건 충족(참고)", NEEDS_CHECK: "확인 필요",
  UNSATISFIED: "미충족", SATISFIED: "충족", UNKNOWN: "모름", REQ_UNPARSED: "본문 요건 미해석", PROVISIONAL_PASS: "임시 통과", STRUCTURE_OK: "구조 조건은 맞음",
};
const CODE_RE = /\b(NOT_ELIGIBLE|ELIGIBLE|NEEDS_CHECK|UNSATISFIED|SATISFIED|UNKNOWN|REQ_UNPARSED|PROVISIONAL_PASS|STRUCTURE_OK)\b/g;
const LABELS = "조건 미충족|조건 충족\\(참고\\)|확인 필요|미충족|충족|모름|본문 요건 미해석|임시 통과|구조 조건은 맞음";
const DUP_RE = new RegExp(`(${LABELS})\\s*\\((${LABELS})\\)`, "g");
export function plainCodes(text: string): string {
  return text.replace(CODE_RE, (c) => CODE_LABEL[c]).replace(DUP_RE, (m, x: string, y: string) => (x === y ? x : m));
}

export function answerTokens(raw: string, chunkIds: ReadonlySet<string>): AnswerToken[] {
  const text = raw
    .replace(HEADING_RE, "$1")
    .replace(LIST_RE, (_m, pre: string) => (pre === "" || pre === "\n" ? pre : pre.trimEnd() + "\n") + "• ");
  const out: AnswerToken[] = [];
  let last = 0;
  for (const m of text.matchAll(CITE_RE)) {
    const idx = m.index ?? 0;
    let before = text.slice(last, idx);
    const id = m[1];
    if (chunkIds.has(id)) {
      pushText(out, before);
      out.push({ kind: "cite", id });
    } else if (id.startsWith("def#")) {
      pushText(out, before);
      out.push({ kind: "def", term: id.slice(4) });
    } else {
      before = before.replace(/[ \t]+$/, ""); // 숨기는 표시 앞의 빈칸이 마침표 앞에 남지 않게
      pushText(out, before);
    }
    last = idx + m[0].length;
  }
  pushText(out, text.slice(last));
  for (const t of out) if (t.kind === "text" || t.kind === "strong") t.text = plainCodes(t.text);
  return out;
}

/** 법령 근거 표시. article_no는 세 가지 모양으로 온다(2026-12-05 운영 시험: "제1항~제3항조", "제[별표 1]조"로 보이던 문제):
 * - 조 번호만("2", "2의2", "제2조") → "제2조"
 * - 조항 문구("제2조 제1항~제3항") → 그대로
 * - 별표("[별표 1]") → "별표 1" */
export function lawArticleLabel(law: string, articleNo: string, title?: string): string {
  const a = articleNo.trim();
  // "2", "2의2", "제2조", "제2조의2" 모양이면 조 번호(m[1])와 가지 번호(m[2])
  const m = a.match(/^(?:제\s*)?(\d+)\s*(?:조)?\s*(?:의\s*(\d+))?\s*(?:조)?$/);
  let article: string;
  if (!a) article = "";
  else if (a.includes("별표")) article = a.replace(/^\[\s*|\s*\]$/g, "");
  else if (m) article = `제${m[1]}조${m[2] ? `의${m[2]}` : ""}`;
  else article = a;
  const head = [law.trim(), article].filter(Boolean).join(" ");
  return title?.trim() ? `${head}(${title.trim()})` : head;
}

// ---------- 대화 보관(탭 안에서만) ----------
// 다른 화면으로 갔다 와도 대화가 남게 sessionStorage에 둔다(탭을 닫으면 사라진다). 저장 실패(사생활 보호 모드·용량)는 조용히 넘긴다.
// 공용 기기에서 다음 사람이 이어 보지 않게(2026-12-04 수정) 대화에 주인(로그인 사용자 ID, 익명은 null)을 붙인다:
//   - 로그아웃하거나 다른 사용자로 바뀌면 지우고 CHAT_RESET_EVENT로 화면 대화도 비운다.
//   - 익명 대화는 이 탭에서 처음 로그인한 사용자만 이어 쓴다(상담 이력 lib/chatHistory와 같은 규칙). 한 번 로그인한 탭의 익명 대화는 다음 로그인 때 지운다.
export type StoredTurn = {
  id: string;
  question: string;
  mode: AgentMode;
  noticeId: string;
  noticeTitle?: string;
  askCount: number;
  events: AgentEvent[];
  error: string;
};
const CHAT_KEY = "jiwongak.chat.v1"; // {owner, turns}. 예전 형식(턴 배열)은 익명으로 본다
const LOGGED_IN_KEY = "jiwongak.chat.logged-in.v1"; // 이 탭에서 로그인한 적이 있는지
const MAX_TURNS = 12; // 최근 턴만 남긴다
const MAX_BYTES = 1_500_000; // 대략 1.5MB(문자 수 기준). 넘으면 오래된 턴부터 버린다

export const CHAT_RESET_EVENT = "jiwongak:chat-reset";

type ChatStore = { owner: string | null; turns: StoredTurn[] };
let chatOwner: string | null | undefined; // 확인한 로그인 사용자(undefined: 아직 모름)
let watching = false;

const validTurns = (v: unknown): StoredTurn[] =>
  Array.isArray(v) ? (v as StoredTurn[]).filter((t) => t && typeof t.id === "string" && Array.isArray(t.events)) : [];

function readStore(): ChatStore {
  try {
    const raw = window.sessionStorage.getItem(CHAT_KEY);
    const v: unknown = raw ? JSON.parse(raw) : null;
    if (Array.isArray(v)) return { owner: null, turns: validTurns(v) };
    if (v && typeof v === "object") {
      const o = v as { owner?: unknown; turns?: unknown };
      return { owner: typeof o.owner === "string" ? o.owner : null, turns: validTurns(o.turns) };
    }
  } catch {
    /* 못 읽으면 빈 대화 */
  }
  return { owner: null, turns: [] };
}

export function loadTurns(): StoredTurn[] {
  const s = readStore();
  // 확인한 사용자와 다른 사람의 대화는 보이지 않는다
  if (chatOwner !== undefined && s.owner !== null && s.owner !== chatOwner) return [];
  return s.turns;
}

export function saveTurns(turns: StoredTurn[]): void {
  try {
    const owner = chatOwner !== undefined ? chatOwner : readStore().owner; // 확인 전이면 저장된 주인을 그대로
    let keep = turns.slice(-MAX_TURNS);
    let raw = JSON.stringify(keep);
    while (keep.length > 1 && raw.length > MAX_BYTES) {
      keep = keep.slice(1);
      raw = JSON.stringify(keep);
    }
    if (raw.length > MAX_BYTES) keep = [];
    if (keep.length) window.sessionStorage.setItem(CHAT_KEY, JSON.stringify({ owner, turns: keep } satisfies ChatStore));
    else window.sessionStorage.removeItem(CHAT_KEY);
  } catch {
    /* 저장하지 못해도 화면 대화는 그대로 */
  }
}

export function clearTurns(): void {
  try {
    window.sessionStorage.removeItem(CHAT_KEY);
  } catch {
    /* 무시 */
  }
}

/** 로그인 사용자(uid, 익명은 null)가 정해지거나 바뀌었을 때 부른다. 이전 사람 대화를 지웠으면 true(화면도 비우라고 알린다) */
export function setChatOwner(uid: string | null): boolean {
  const prev = chatOwner;
  chatOwner = uid;
  let seen = false;
  try {
    seen = window.sessionStorage.getItem(LOGGED_IN_KEY) != null;
    if (uid != null) window.sessionStorage.setItem(LOGGED_IN_KEY, "1");
  } catch {
    /* 무시 */
  }
  if (prev != null && prev !== uid) clearProfile(); // 앞사람이 넣은 조건(직원 수·매출 등)으로 다음 사람을 판정하지 않게
  const s = readStore();
  let reset = prev != null && prev !== uid; // 화면에 있던 로그인 사용자 대화(저장 실패로 저장소에 없어도)
  if (s.turns.length && s.owner !== uid) {
    if (s.owner === null && uid != null && !seen) {
      saveTurns(s.turns); // 익명 → 이 탭의 첫 로그인: 이어 쓴다(주인을 uid로)
    } else reset = true;
  }
  if (reset) {
    clearTurns();
    try {
      window.dispatchEvent(new Event(CHAT_RESET_EVENT));
    } catch {
      /* 무시 */
    }
  }
  return reset;
}

/** 로그인 상태를 보고 대화 주인을 맞춘다. 로그인·로그아웃하면 다시 맞춘다(한 번만 연결) */
export function watchChatOwner(): void {
  if (watching) return;
  watching = true;
  void supabase().then(async (sb) => {
    if (!sb) {
      watching = false; // 로그인을 쓰지 않거나 설정을 못 읽었다: 대화는 건드리지 않는다
      return;
    }
    const uid = await sb.auth
      .getSession()
      .then((r) => r.data.session?.user?.id ?? null)
      .catch(() => undefined);
    if (uid !== undefined) setChatOwner(uid);
    sb.auth.onAuthStateChange((event, session) => {
      if (event === "SIGNED_IN" || event === "SIGNED_OUT") setChatOwner(session?.user?.id ?? null);
    });
  });
}
