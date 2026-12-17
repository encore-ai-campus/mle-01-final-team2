"use client";
// 오른쪽 아래에 늘 떠 있는 챗봇 버튼과 창(2026-12-03 사용자 결정, 팀 검토 전). 스크롤해도 같은 자리에 있다.
// 한 번 연 창은 닫아도 지우지 않고 숨겨 두므로 대화가 이어진다. '이 공고에 질문'(openChat)을 누르면 열면서 그 공고를 대상으로 정한다.
// /chat(전체 화면 챗봇)과 로그인 화면에서는 보이지 않는다.
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import ChatPanel, { type ChatRequest } from "@/components/ChatPanel";
import Gaki from "@/components/Gaki";
import { OPEN_CHAT, type OpenChatDetail } from "@/lib/chatBus";

export default function ChatWidget() {
  const pathname = usePathname() ?? "";
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false); // 크게 보기(화면 표시만 바뀐다, 2026-12-08)
  const [mounted, setMounted] = useState(false);
  const [request, setRequest] = useState<ChatRequest | null>(null);
  // 버튼 옆 인사 말풍선: 탭마다 처음 한 번, 몇 초 뒤 사라진다(열면 바로 사라진다). 2026-12-15
  const [hello, setHello] = useState(false);
  useEffect(() => {
    try {
      if (sessionStorage.getItem("gaki-hello")) return;
      sessionStorage.setItem("gaki-hello", "1");
    } catch {
      return;
    }
    const on = setTimeout(() => setHello(true), 1200);
    const off = setTimeout(() => setHello(false), 9000);
    return () => {
      clearTimeout(on);
      clearTimeout(off);
    };
  }, []);

  // 휴대폰에서 버튼이 폼의 선택 버튼·바닥글 링크를 가리지 않게, 아래로 스크롤하면 숨기고 위로 올리거나 맨 위에 닿으면 다시 보인다
  // (2026-12-17 디자인 피드백). 숨기는 모양은 chat.css의 .chat-fab.tucked(600px 이하만)
  const [tucked, setTucked] = useState(false);
  useEffect(() => {
    let lastY = window.scrollY;
    const onScroll = () => {
      const y = window.scrollY;
      if (y < 80 || y < lastY - 4) setTucked(false);
      else if (y > lastY + 4) setTucked(true);
      lastY = y;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);
  useEffect(() => setTucked(false), [pathname]);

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
    // Esc: 크게 보는 중이면 먼저 작게, 아니면 닫는다
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (expanded) setExpanded(false);
      else setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, expanded]);

  if (pathname.startsWith("/chat") || pathname.startsWith("/login")) return null;
  // 입력 칸이 많은 화면은 휴대폰에서 떠 있는 버튼을 숨긴다(위 메뉴 'AI 상담'·본문 '각이에게 묻기'로 연다, 2026-12-17)
  const quiet = ["/find", "/my", "/apply"].some((p) => pathname.startsWith(p));

  return (
    <>
      {mounted && open && expanded && <div className="chat-backdrop" aria-hidden="true" onClick={() => setExpanded(false)} />}
      {mounted && (
        <div className={`chat-widget${open ? " open" : ""}${expanded ? " expanded" : ""}`} role="dialog" aria-label="지원각 챗봇" aria-hidden={!open}>
          <ChatPanel
            variant="widget"
            request={request}
            onClose={() => setOpen(false)}
            expanded={expanded}
            onToggleExpand={() => setExpanded((x) => !x)}
          />
        </div>
      )}
      {hello && !open && !tucked && !quiet && (
        <button type="button" className="chat-hello" onClick={() => setHello(false)} aria-label="인사 닫기">
          궁금한 건 각이에게 물어보세요!
        </button>
      )}
      <button
        type="button"
        className={`chat-fab${open ? " open" : ""}${open && expanded ? " hidden" : ""}${tucked && !open ? " tucked" : ""}${quiet ? " quiet" : ""}`}
        aria-expanded={open}
        aria-label={open ? "챗봇 닫기" : "챗봇 열기(각이에게 묻기)"}
        onClick={() => {
          setMounted(true);
          setHello(false);
          setOpen((o) => !o);
        }}
      >
        {open ? (
          "×"
        ) : (
          <>
            <Gaki size={38} className="fab-gaki" />
            <span className="fab-label">각이에게 묻기</span>
          </>
        )}
      </button>
    </>
  );
}
