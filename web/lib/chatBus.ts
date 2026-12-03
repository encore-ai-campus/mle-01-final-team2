// 오른쪽 아래 챗봇(ChatWidget)을 여는 신호. '이 공고에 질문' 버튼은 화면을 옮기지 않고 이 신호로 챗봇을 연다
// (2026-12-03 사용자 결정, 팀 검토 전: 챗봇은 따로 탭이 아니라 스크롤해도 따라다니는 버튼).
export const OPEN_CHAT = "jiwongak:open-chat";
export type OpenChatDetail = { noticeId?: string; title?: string; threadId?: string };

export function openChat(detail: OpenChatDetail = {}): void {
  window.dispatchEvent(new CustomEvent<OpenChatDetail>(OPEN_CHAT, { detail }));
}
