"use client";
// SCR-04 챗봇 전체 화면(/chat). 평소에는 오른쪽 아래 떠 있는 챗봇(ChatWidget)을 쓰고, 이 주소는 예전 링크와 넓은 화면용으로 남긴다.
import ChatPanel from "@/components/ChatPanel";

export default function ChatPage() {
  return <ChatPanel variant="page" />;
}
