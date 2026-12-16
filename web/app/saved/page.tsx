"use client";
// 관심 공고(/saved): 별표한 공고를 신청 단계(보드)와 마감 달력으로 관리한다(2026-12-16 사용자 결정, 팀 검토 전). 로그인 없이도 이 기기에서 쓴다
import SavedBoard from "@/components/ApplicationBoard";

export default function SavedPage() {
  return (
    <main className="saved-page">
      <SavedBoard />
    </main>
  );
}
