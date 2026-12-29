"use client";
// 마감 캘린더(/calendar): 관심 공고 안의 보기 전환이던 달력을 머리글 메뉴로 뺐다(2026-12-29 멘토링, 팀 검토 전)
import Link from "next/link";

import DeadlineCalendar, { ExportButton } from "@/components/DeadlineCalendar";
import { useSaved } from "@/lib/local";

export default function CalendarPage() {
  const { saved } = useSaved();
  return (
    <main className="saved-page">
      <div className="saved-head">
        <h1>마감 캘린더</h1>
        <div className="row saved-tools">
          <ExportButton items={saved} />
        </div>
      </div>
      {saved.length === 0 && (
        <section className="panel muted">
          아직 캘린더에 넣은 공고가 없습니다. <Link href="/find">공고 찾기</Link>에서 ☆를 누르거나 공고 화면에서 &lsquo;캘린더에 추가&rsquo;를 누르면 마감일이 여기에 보입니다.
        </section>
      )}
      <DeadlineCalendar items={saved} />
    </main>
  );
}
