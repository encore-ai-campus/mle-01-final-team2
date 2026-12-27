"use client";
import ChatHistory from "@/components/ChatHistory";
import ChatStoreConsent from "@/components/ChatStoreConsent";

export default function MyChatsPage() {
  return (
    <>
      <h2>상담 이력</h2>
      <ChatStoreConsent />
      <ChatHistory />
    </>
  );
}
