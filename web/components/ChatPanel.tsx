"use client";
// SCR-04 챗봇(/chat): 조건 폼 + 대화 패널. 질문마다 /api/chat(SSE)로 멀티 에이전트를 부르고, 턴마다 판정 카드·검색 근거·정의·설명을 보인다.
// 판정은 규칙 평가기가 하고, 모델은 설명만 한다. 처리 과정(의도·계획·검색)은 답변 아래 '처리 과정 보기'에 접어 둔다.
// 최근 3턴 이력과 마지막 답이 가리킨 공고를 같이 보내 "그 공고 마감은?" 같은 이어 묻기를 푼다('새 대화'로 비운다).
// 대상 공고: /chat?notice=<id>로 들어오거나 판정 카드의 '이 공고에 질문'을 누르면 칩으로 보이고 notice_id로 보낸다.
// 대화는 탭 안(sessionStorage)에 남겨 다른 화면에 갔다 와도 이어진다. 로그아웃·다른 사용자로 바뀌면 비운다.
// variant="widget"이면 오른쪽 아래 떠 있는 챗봇 창(ChatWidget) 안에 들어간다. 대상 공고는 request로 받는다.
import { useCallback, useEffect, useRef, useState } from "react";

import ChatResult from "@/components/ChatResult";
import RegionSelect from "@/components/RegionSelect";
import { CHAT_RESET_EVENT, chatContext, clearTurns, loadTurns, saveTurns, streamChat, watchChatOwner, type AgentMode, type ChatBody, type StoredTurn } from "@/lib/chat";
import { archiveThread, getThread } from "@/lib/chatHistory";
import { AGENT, num, PII_WARNING } from "@/lib/labels";
import { loadProfile } from "@/lib/profile";
import type { AgentEvent } from "@/lib/sse";
import "@/app/chat/chat.css";

type Turn = StoredTurn & { running: boolean };
type Scope = { id: string; title: string };
export type ChatRequest = { noticeId?: string; title?: string; threadId?: string; nonce: number };

const MODES: AgentMode[] = ["auto", "eligibility", "notice_qa", "definition"];
const EXAMPLES: Record<AgentMode, string> = {
  auto: "서울에서 창업 2년 차인데 신청할 만한 지원사업 알려줘",
  eligibility: "내 조건으로 신청 자격이 되는 공고를 찾아줘",
  notice_qa: "신청 방법과 제출 서류가 뭐야?",
  definition: "중소기업의 정의가 뭐야?",
};
// 처음 화면 예시 질문(2026-12-08): 대상 공고가 있으면 그 공고 내용, 없으면 찾기·용어
const SCOPED_EXAMPLES = ["지원 내용이 뭐야?", "제출 서류 알려줘", "신청 기간이 언제야?"];
const OPEN_EXAMPLES = ["내 조건으로 신청할 만한 공고 찾아줘", "예비창업자가 받을 수 있는 지원사업 알려줘", "중소기업의 정의가 뭐야?"];

/** 접힌 '내 조건' 한 줄 요약. 지역 이름은 목록을 다시 읽지 않고 '지역 선택함'으로만 보인다 */
function condSummary(f: { region: string; business_age_years: string; founder_age: string; pre_founder: string }): string {
  const out: string[] = [];
  if (f.region) out.push("지역 선택함");
  if (f.pre_founder === "yes") out.push("예비창업자");
  if (f.pre_founder === "no") out.push("창업 후");
  if (f.business_age_years) out.push(`업력 ${f.business_age_years}년`);
  if (f.founder_age) out.push(`대표 ${f.founder_age}세`);
  return out.length ? out.join(" · ") : "입력한 조건 없음";
}

const STOPPED = "화면을 떠나면서 답변이 중단됐습니다. 다시 시도를 눌러 주세요.";
const MAX_INPUT_HEIGHT = 160;

const newId = () => `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
const toStored = (ts: Turn[]): StoredTurn[] =>
  ts.map((t) => ({
    id: t.id,
    question: t.question,
    mode: t.mode,
    noticeId: t.noticeId,
    noticeTitle: t.noticeTitle,
    askCount: t.askCount,
    events: t.events,
    error: t.running ? t.error || STOPPED : t.error,
  }));

export default function ChatPanel({
  variant = "page",
  request = null,
  onClose,
  expanded = false,
  onToggleExpand,
}: {
  variant?: "page" | "widget";
  request?: ChatRequest | null;
  onClose?: () => void;
  /** 떠 있는 창을 크게 보는 중인지(화면 표시만 바뀐다) */
  expanded?: boolean;
  onToggleExpand?: () => void;
}) {
  const widget = variant === "widget";
  const [form, setForm] = useState({ region: "", business_age_years: "", founder_age: "", pre_founder: "" });
  const [question, setQuestion] = useState(EXAMPLES.auto);
  const [mode, setMode] = useState<AgentMode>("auto");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [scope, setScope] = useState<Scope | null>(null);
  const [manualId, setManualId] = useState("");
  const [condOpen, setCondOpen] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement | null>(null);
  const input = useRef<HTMLTextAreaElement | null>(null);
  const latest = useRef<Turn[]>([]);
  latest.current = turns;
  const running = turns.some((t) => t.running);

  /** 대상 공고를 정하고 제목을 불러온다(제목을 못 읽으면 id를 그대로 보인다). */
  const pickNotice = useCallback((id: string, title?: string) => {
    const nid = id.trim();
    if (!nid) return;
    setScope({ id: nid, title: title || nid });
    if (title) return;
    fetch(`/api/notices/${encodeURIComponent(nid)}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        const t = d && typeof d.title === "string" ? d.title : "";
        if (t) setScope((cur) => (cur && cur.id === nid ? { ...cur, title: t } : cur));
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    // 공고 찾기(SCR-01)에서 넣은 조건을 그대로 쓴다(같은 탭 안에서만)
    const p = loadProfile();
    if (p) {
      setForm((f) => ({ ...f, region: p.region, business_age_years: p.business_age_years, founder_age: p.founder_age, pre_founder: p.pre_founder }));
      // 공고 찾기에서 조건을 이미 넣었으면 다시 묻지 않게 한 줄로 접어 둔다(2026-12-08, 화면 표시만)
      if (p.region || p.business_age_years || p.founder_age || p.pre_founder) setCondOpen(false);
    }
    const saved = loadTurns();
    if (saved.length) {
      setTurns(saved.map((t) => ({ ...t, running: false })));
      setQuestion("");
      setCondOpen(false);
    }
    if (!widget) {
      try {
        const nid = new URLSearchParams(window.location.search).get("notice");
        if (nid) {
          pickNotice(nid);
          setMode((m) => (m === "eligibility" || m === "definition" ? "auto" : m));
          if (!saved.length) setQuestion(EXAMPLES.notice_qa);
        }
      } catch {
        /* 주소를 읽지 못하면 대상 공고 없이 시작 */
      }
    }
    setLoaded(true);
  }, [pickNotice, widget]);

  // 로그아웃하거나 다른 사용자로 바뀌면 이전 사람 대화를 화면에서도 비운다(lib/chat의 setChatOwner가 알린다)
  useEffect(() => {
    const reset = () => {
      abort.current?.abort();
      setTurns([]);
      setQuestion("");
      setCondOpen(true);
    };
    window.addEventListener(CHAT_RESET_EVENT, reset);
    watchChatOwner();
    return () => window.removeEventListener(CHAT_RESET_EVENT, reset);
  }, []);

  // 떠 있는 챗봇: '이 공고에 질문'을 누를 때마다(nonce) 그 공고를 대상으로 정하고 입력창에 둔다
  useEffect(() => {
    if (!request) return;
    // 마이페이지 '상담 이력'에서 '이어서 보기': 그 대화를 불러온다
    if (request.threadId) {
      const th = getThread(request.threadId);
      if (th) {
        abort.current?.abort();
        setTurns(th.turns.map((t) => ({ ...t, running: false })));
        setCondOpen(false);
        const last = [...th.turns].reverse().find((t) => t.noticeId);
        if (last) setScope({ id: last.noticeId, title: last.noticeTitle || last.noticeId });
      }
      return;
    }
    if (!request.noticeId) return;
    pickNotice(request.noticeId, request.title);
    setMode((m) => (m === "eligibility" || m === "definition" ? "auto" : m));
    setQuestion((q) => (!q.trim() || Object.values(EXAMPLES).includes(q) ? EXAMPLES.notice_qa : q));
    setTimeout(() => input.current?.focus(), 50);
  }, [request, pickNotice]);

  // 답변이 끝날 때마다 저장(스트리밍 중에는 저장하지 않는다). 화면을 떠날 때도 저장하고 진행 중인 답변은 멈춘다
  useEffect(() => {
    if (loaded && !running) {
      saveTurns(toStored(turns));
      archiveThread(toStored(turns)); // 마이페이지 '상담 이력'(이 기기 브라우저)
    }
  }, [turns, running, loaded]);
  useEffect(
    () => () => {
      abort.current?.abort();
      if (latest.current.length) saveTurns(toStored(latest.current));
    },
    [],
  );

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  const grow = () => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_INPUT_HEIGHT)}px`;
  };
  useEffect(grow, [question]);

  const patch = (id: string, f: (t: Turn) => Partial<Turn>) => setTurns((ts) => ts.map((t) => (t.id === id ? { ...t, ...f(t) } : t)));

  async function send(q: string, m: AgentMode, askCount: number, noticeId: string, noticeTitle?: string) {
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    const id = newId();
    const ctx = chatContext(turns); // 이번 턴을 더하기 전의 끝난 턴들
    setTurns((ts) => [...ts, { id, question: q, mode: m, noticeId, noticeTitle, askCount, events: [], running: true, error: "" }]);
    setCondOpen(false); // 첫 질문 뒤에는 조건 칸을 접어 대화가 보이게 한다
    const body: ChatBody = {
      question: q,
      agent: m,
      notice_id: noticeId || null,
      ask_count: askCount,
      history: ctx.history,
      last_notice_ids: ctx.last_notice_ids,
      profile: {
        region: form.region || null,
        business_age_years: num(form.business_age_years),
        founder_age: num(form.founder_age),
        pre_founder: form.pre_founder === "" ? null : form.pre_founder === "yes",
      },
    };
    const err = await streamChat(body, (e: AgentEvent) => patch(id, (t) => ({ events: [...t.events, e] })), ctl.signal);
    patch(id, () => ({ running: false, error: err }));
  }

  function submit(ev: React.FormEvent) {
    ev.preventDefault();
    if (!question.trim() || running) return;
    send(question.trim(), mode, 0, scope?.id ?? "", scope?.title);
    setQuestion("");
  }

  function dropScope() {
    setScope(null);
    if (widget) return;
    try {
      const u = new URL(window.location.href);
      if (u.searchParams.has("notice")) {
        u.searchParams.delete("notice");
        window.history.replaceState(null, "", u.pathname + u.search + u.hash);
      }
    } catch {
      /* 주소를 못 바꿔도 칩은 지운다 */
    }
  }

  function askAbout(id: string, title: string) {
    pickNotice(id, title);
    if (!question.trim() || Object.values(EXAMPLES).includes(question)) setQuestion(EXAMPLES.notice_qa);
    input.current?.focus();
  }

  function newChat() {
    abort.current?.abort();
    setTurns([]);
    clearTurns();
    setCondOpen(true);
  }

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  const Root = widget ? "div" : "main";
  return (
    <Root className={widget ? "chat-panel widget" : "chat-page"}>
      <div className="card-head chat-head">
        {widget ? <strong>지원각 챗봇</strong> : <h1>챗봇</h1>}
        <span className="row" style={{ marginTop: 0 }}>
          {turns.length > 0 && (
            <button type="button" onClick={newChat} disabled={running}>
              새 대화
            </button>
          )}
          {onToggleExpand && (
            <button
              type="button"
              className="chat-expand"
              onClick={onToggleExpand}
              aria-pressed={expanded}
              aria-label={expanded ? "챗봇 작게 보기" : "챗봇 크게 보기"}
              title={expanded ? "작게 보기" : "크게 보기"}
            >
              <span aria-hidden="true">{expanded ? "⤡" : "⤢"}</span>
              <span className="chat-expand-text">{expanded ? "작게" : "크게"}</span>
            </button>
          )}
          {onClose && (
            <button type="button" className="chat-close" onClick={onClose} aria-label="챗봇 닫기">
              ×
            </button>
          )}
        </span>
      </div>
      <div className="chat-scroll">
      <div className="muted chat-intro">
        조건과 질문을 넣으면 규칙 평가기가 판정하고, 모델은 그 근거를 설명만 합니다. 판정 결과는 신청 가능 여부를 보장하지 않습니다.
      </div>

      <details className="panel" open={condOpen} onToggle={(e) => setCondOpen((e.currentTarget as HTMLDetailsElement).open)}>
        <summary>
          <strong>내 조건</strong>{" "}
          {condOpen ? (
            <span className="muted">(비워 둔 칸은 &lsquo;모름&rsquo;이며 &lsquo;제한 없음&rsquo;으로 보지 않습니다)</span>
          ) : (
            <span className="cond-line">{condSummary(form)} · 눌러서 수정</span>
          )}
        </summary>
        <form className="grid-form" onSubmit={(e) => e.preventDefault()}>
          <div className="grid">
            <RegionSelect value={form.region} onChange={set("region")} />
            <label>
              업력(년)
              <input type="number" min={0} step="0.5" value={form.business_age_years} onChange={set("business_age_years")} placeholder="모름" />
            </label>
            <label>
              대표자 만 나이
              <input type="number" min={0} max={120} value={form.founder_age} onChange={set("founder_age")} placeholder="모름" />
            </label>
            <label>
              예비창업자
              <select value={form.pre_founder} onChange={set("pre_founder")}>
                <option value="">모름</option>
                <option value="yes">예</option>
                <option value="no">아니오</option>
              </select>
            </label>
          </div>
        </form>
        <details className="advanced">
          <summary className="muted">고급</summary>
          <div className="row">
            <label className="grow">
              공고 ID 직접 지정
              <input value={manualId} onChange={(e) => setManualId(e.target.value)} placeholder="공고 상세 주소의 ID" />
            </label>
            <button
              type="button"
              disabled={!manualId.trim()}
              onClick={() => {
                pickNotice(manualId);
                setManualId("");
              }}
            >
              대상으로 지정
            </button>
          </div>
          <div className="muted">보통은 공고 카드의 &lsquo;이 공고에 질문&rsquo;이나 공고 상세에서 챗봇으로 들어오면 자동으로 정해집니다.</div>
        </details>
      </details>

      <div className="chat">
        {turns.length === 0 && (
          <div className="empty">
            <div className="muted">아래에 질문을 입력하거나 예시를 눌러 보세요. 질문 종류를 고르지 않으면 질문을 보고 자동으로 나눕니다.</div>
            {/* 예시 질문: 누르면 입력칸에 넣기만 한다(보내기는 사용자가) */}
            <div className="ask-examples" aria-label="예시 질문">
              {(scope ? SCOPED_EXAMPLES : OPEN_EXAMPLES).map((q) => (
                <button
                  key={q}
                  type="button"
                  className="chip"
                  onClick={() => {
                    setQuestion(q);
                    input.current?.focus();
                  }}
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}
        {turns.map((t, i) => (
          <div key={t.id}>
            <div className="msg user">
              <div className="msg-meta">
                나 · {AGENT[t.mode]}
                {t.noticeId ? ` · 공고: ${t.noticeTitle || t.noticeId}` : ""}
                {t.askCount ? ` · 되묻기 ${t.askCount}회 뒤` : ""}
              </div>
              {t.question}
            </div>
            <div className="msg assistant">
              <div className="msg-meta">지원각{t.running ? " · 확인 중…" : ""}</div>
              <ChatResult
                events={t.events}
                turnKey={t.id}
                running={t.running}
                onAskContinue={i === turns.length - 1 ? () => send(t.question, t.mode, t.askCount + 1, t.noticeId, t.noticeTitle) : undefined}
                onAskNotice={askAbout}
              />
              {t.error && (
                <div className="banner">
                  {t.error}{" "}
                  <button type="button" className="link" onClick={() => send(t.question, t.mode, t.askCount, t.noticeId, t.noticeTitle)} disabled={running}>
                    다시 시도
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
        <div ref={bottom} />
      </div>
      </div>

      <form className="panel composer" onSubmit={submit}>
        {scope && (
          <div className="scope-chip" title={scope.id}>
            <span className="muted">대상 공고</span> <span className="chip-title">{scope.title}</span>
            <button type="button" className="chip-x" onClick={dropScope} aria-label="대상 공고 지우기">
              ×
            </button>
          </div>
        )}
        <div className="composer-row">
          <select
            className="mode-select"
            value={mode}
            aria-label="질문 종류"
            onChange={(e) => {
              const m = e.target.value as AgentMode;
              setMode(m);
              if (!question.trim() || Object.values(EXAMPLES).includes(question)) setQuestion(EXAMPLES[m]);
            }}
          >
            {MODES.map((m) => (
              <option key={m} value={m}>
                {AGENT[m]}
              </option>
            ))}
          </select>
          <textarea
            ref={input}
            rows={1}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            // 예시 질문이 들어 있으면 포커스 때 전체 선택해 입력하면 바뀌게 한다(이어 붙지 않게). Enter는 예시 그대로 보낸다.
            onFocus={(e) => {
              if (Object.values(EXAMPLES).includes(question)) e.currentTarget.select();
            }}
            onMouseUp={(e) => {
              const t = e.currentTarget;
              if (Object.values(EXAMPLES).includes(question) && t.selectionStart === 0 && t.selectionEnd === question.length) e.preventDefault();
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                (e.currentTarget.form as HTMLFormElement).requestSubmit();
              }
            }}
            maxLength={1000}
            aria-label="질문"
            placeholder={scope ? "이 공고에 대해 물어보세요 (식별 정보는 넣지 마세요)" : "질문을 입력하세요 (식별 정보는 넣지 마세요)"}
          />
          {running ? (
            <button type="button" onClick={() => abort.current?.abort()}>
              중지
            </button>
          ) : (
            <button className="primary" disabled={!question.trim()}>
              보내기
            </button>
          )}
        </div>
        <div className="muted composer-hint">Enter 보내기 · Shift+Enter 줄바꿈 · {PII_WARNING}</div>
      </form>
    </Root>
  );
}
