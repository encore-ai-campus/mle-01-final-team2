"use client";
// 마이페이지 '상담 이력': 챗봇 대화 묶음(lib/chatHistory). 로그인하면 계정에, 아니면 이 기기 브라우저에 남는다. '이어서 보기'는 오른쪽 아래 챗봇 창에 그 대화를 불러온다.
// 검색(질문·답변·공고 이름)과 공고별 묶어 보기(2026-12-03 사용자 결정, 팀 검토 전).
import { useEffect, useMemo, useState } from "react";

import { openChat } from "@/lib/chatBus";
import {
  answerPreview,
  deleteThread,
  ensureHistorySync,
  historyMode,
  HISTORY_EVENT,
  loadThreads,
  threadNotice,
  threadText,
  type ChatThread,
} from "@/lib/chatHistory";
import { day } from "@/lib/labels";

type View = "recent" | "notice";
type Group = { key: string; title: string; noticeId: string; threads: ChatThread[] };
const NO_NOTICE = "공고를 고르지 않은 대화";

function ThreadCard({ t }: { t: ChatThread }) {
  const preview = answerPreview(t);
  return (
    <section className="panel notice-card">
      <div className="card-head">
        <h2 style={{ fontSize: 15 }}>{t.title || "(질문 없음)"}</h2>
        <span className="muted">{day(t.updated_at)}</span>
      </div>
      <div className="meta">
        질문 {t.turns.length}개{t.notice_title ? ` · 대상 공고: ${t.notice_title}` : ""}
      </div>
      {preview && <div className="muted history-preview">{preview}</div>}
      <div className="row card-actions">
        <button type="button" className="btn primary" onClick={() => openChat({ threadId: t.id })}>
          이어서 보기
        </button>
        <button type="button" className="link" onClick={() => deleteThread(t.id)}>
          삭제
        </button>
      </div>
    </section>
  );
}

export default function ChatHistory() {
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [mode, setMode] = useState<"server" | "local">("local");
  const [q, setQ] = useState("");
  const [view, setView] = useState<View>("recent");
  useEffect(() => {
    const load = () => {
      setThreads(loadThreads());
      setMode(historyMode());
    };
    load();
    void ensureHistorySync();
    window.addEventListener(HISTORY_EVENT, load);
    window.addEventListener("storage", load);
    return () => {
      window.removeEventListener(HISTORY_EVENT, load);
      window.removeEventListener("storage", load);
    };
  }, []);

  const texts = useMemo(() => new Map(threads.map((t) => [t.id, threadText(t)])), [threads]);
  const shown = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return words.length ? threads.filter((t) => words.every((w) => (texts.get(t.id) ?? "").includes(w))) : threads;
  }, [threads, texts, q]);
  const groups = useMemo(() => {
    const m = new Map<string, Group>();
    for (const t of shown) {
      const n = threadNotice(t);
      const key = n ? n.id || n.title : "";
      const g = m.get(key) ?? { key, title: n?.title || NO_NOTICE, noticeId: n?.id ?? "", threads: [] };
      g.threads.push(t);
      m.set(key, g);
    }
    // 공고 있는 묶음을 최근 대화 순으로, '공고 없음'은 맨 뒤
    return [...m.values()].sort((a, b) => (a.key === "" ? 1 : b.key === "" ? -1 : a.threads[0].updated_at < b.threads[0].updated_at ? 1 : -1));
  }, [shown]);

  return (
    <>
      <div className="muted">
        {mode === "server"
          ? "챗봇 대화를 내 계정에 최근 10개까지 저장합니다. 로그인하면 다른 기기에서도 보이고, 지우면 계정에서도 지워집니다."
          : "챗봇 대화는 이 기기 브라우저에만 최근 10개까지 남습니다. 로그인하면 계정에 저장해 다른 기기에서도 볼 수 있습니다."}
        {threads.length > 0 && (
          <>
            {" "}
            <button type="button" className="link" onClick={() => deleteThread(null)}>
              모두 지우기
            </button>
          </>
        )}
      </div>
      {threads.length === 0 && (
        <div className="panel muted">
          아직 상담 이력이 없습니다.{" "}
          <button type="button" className="link" onClick={() => openChat()}>
            챗봇 열기
          </button>
        </div>
      )}
      {threads.length > 0 && (
        <div className="history-tools">
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="질문·답변·공고 이름으로 찾기"
            aria-label="상담 이력 검색"
          />
          <div className="quick-chips" role="group" aria-label="보기 방식">
            <button type="button" className={`chip${view === "recent" ? " on" : ""}`} aria-pressed={view === "recent"} onClick={() => setView("recent")}>
              최근순
            </button>
            <button type="button" className={`chip${view === "notice" ? " on" : ""}`} aria-pressed={view === "notice"} onClick={() => setView("notice")}>
              공고별로 묶기
            </button>
          </div>
        </div>
      )}
      {threads.length > 0 && q.trim() && (
        <div className="muted" aria-live="polite">
          {shown.length ? `'${q.trim()}' 검색 결과 ${shown.length}개` : `'${q.trim()}'와 맞는 대화가 없습니다.`}
        </div>
      )}
      {view === "recent" ? (
        <div className="notice-list">
          {shown.map((t) => (
            <ThreadCard key={t.id} t={t} />
          ))}
        </div>
      ) : (
        groups.map((g) => (
          <section className="history-group" key={g.key || "none"}>
            <div className="history-group-head">
              <h3>
                {g.title} <span className="muted">· 대화 {g.threads.length}개</span>
              </h3>
              {g.noticeId && (
                <div className="row">
                  <a className="link" href={`/notices/${encodeURIComponent(g.noticeId)}`}>
                    공고 상세
                  </a>
                  <button type="button" className="link" onClick={() => openChat({ noticeId: g.noticeId, title: g.title })}>
                    이 공고로 새로 묻기
                  </button>
                </div>
              )}
            </div>
            <div className="notice-list">
              {g.threads.map((t) => (
                <ThreadCard key={t.id} t={t} />
              ))}
            </div>
          </section>
        ))
      )}
    </>
  );
}
