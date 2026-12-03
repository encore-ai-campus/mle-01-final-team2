"use client";
// 오른쪽 아래에 늘 떠 있는 챗봇 버튼과 창(2026-12-03 사용자 결정, 팀 검토 전). 스크롤해도 같은 자리에 있다.
// 한 번 연 창은 닫아도 지우지 않고 숨겨 두므로 대화가 이어진다. '이 공고에 질문'(openChat)을 누르면 열면서 그 공고를 대상으로 정한다.
// /chat(전체 화면 챗봇)과 로그인 화면에서는 보이지 않는다.
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import ChatPanel, { type ChatRequest } from "@/components/ChatPanel";
import { OPEN_CHAT, type OpenChatDetail } from "@/lib/chatBus";

export default function ChatWidget() {
  const pathname = usePathname() ?? "";
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [request, setRequest] = useState<ChatRequest | null>(null);

  useEffect(() => {
    const onOpen = (e: Event) => {
      const d = (e as CustomEvent<OpenChatDetail>).detail ?? {};
      setMounted(true);
      setOpen(true);
      if (d.noticeId || d.threadId) setRequest({ noticeId: d.noticeId, title: d.title, threadId: d.threadId, nonce: Date.now() });
    };
    window.addEventListener(OPEN_CHAT, onOpen);
    return () => window.removeEventListener(OPEN_CHAT, onOpen);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (pathname.startsWith("/chat") || pathname.startsWith("/login")) return null;

  return (
    <>
      {mounted && (
        <div className={`chat-widget${open ? " open" : ""}`} role="dialog" aria-label="지원각 챗봇" aria-hidden={!open}>
          <ChatPanel variant="widget" request={request} onClose={() => setOpen(false)} />
        </div>
      )}
      <button
        type="button"
        className={`chat-fab${open ? " open" : ""}`}
        aria-expanded={open}
        aria-label={open ? "챗봇 닫기" : "챗봇 열기"}
        onClick={() => {
          setMounted(true);
          setOpen((o) => !o);
        }}
      >
        {open ? (
          "×"
        ) : (
          <>
            <span aria-hidden="true">💬</span>
            <span className="fab-label"> 챗봇</span>
          </>
        )}
      </button>
    </>
  );
}
