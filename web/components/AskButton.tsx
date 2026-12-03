"use client";
// '이 공고에 질문': 오른쪽 아래 챗봇을 열고 이 공고를 대상으로 지정한다(화면은 그대로).
import { openChat } from "@/lib/chatBus";

export default function AskButton({
  noticeId,
  title,
  className = "btn",
  children = "이 공고에 질문",
}: {
  noticeId?: string;
  title?: string | null;
  className?: string;
  children?: React.ReactNode;
}) {
  return (
    <button type="button" className={className} onClick={() => openChat({ noticeId, title: title ?? undefined })}>
      {children}
    </button>
  );
}
