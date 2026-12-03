"use client";
// 마이페이지 '상담 이력': 챗봇 대화 묶음(lib/chatHistory). 로그인하면 계정에, 아니면 이 기기 브라우저에 남는다. '이어서 보기'는 오른쪽 아래 챗봇 창에 그 대화를 불러온다.
import { useEffect, useState } from "react";

import { openChat } from "@/lib/chatBus";
import { answerPreview, deleteThread, ensureHistorySync, historyMode, HISTORY_EVENT, loadThreads, type ChatThread } from "@/lib/chatHistory";
import { day } from "@/lib/labels";

export default function ChatHistory() {
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [mode, setMode] = useState<"server" | "local">("local");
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
      <div className="notice-list">
        {threads.map((t) => (
          <section className="panel notice-card" key={t.id}>
            <div className="card-head">
              <h2 style={{ fontSize: 15 }}>{t.title || "(질문 없음)"}</h2>
              <span className="muted">{day(t.updated_at)}</span>
            </div>
            <div className="meta">
              질문 {t.turns.length}개{t.notice_title ? ` · 대상 공고: ${t.notice_title}` : ""}
            </div>
            {answerPreview(t) && <div className="muted history-preview">{answerPreview(t)}</div>}
            <div className="row card-actions">
              <button type="button" className="btn primary" onClick={() => openChat({ threadId: t.id })}>
                이어서 보기
              </button>
              <button type="button" className="link" onClick={() => deleteThread(t.id)}>
                삭제
              </button>
            </div>
          </section>
        ))}
      </div>
    </>
  );
}
