"use client";
// 관심 공고 목록(마이페이지). 로그인하면 내 계정(서버)에 저장한 목록, 아니면 이 기기 브라우저 목록. 마감 가까운 순.
import Link from "next/link";
import { useMemo } from "react";

import AskButton from "@/components/AskButton";
import { DdayBadge, SaveStar } from "@/components/NoticeBits";
import { day, daysLeft, SOURCE } from "@/lib/labels";
import { useSaved } from "@/lib/local";

export default function SavedNotices() {
  const { saved, mode } = useSaved();
  const rows = useMemo(() => [...saved].sort((a, b) => (daysLeft(a.deadline) ?? 1e9) - (daysLeft(b.deadline) ?? 1e9)), [saved]);
  return (
    <>
      <div className="muted">
        {mode === "server"
          ? "관심 공고는 내 계정에 저장됩니다. 같은 계정으로 로그인한 다른 기기에서도 보입니다."
          : "관심 공고는 이 기기 브라우저에만 저장됩니다(서버 전송 없음). 로그인하면 내 계정에 저장되고 이 기기의 목록도 한 번 옮겨집니다."}
      </div>
      {rows.length === 0 && (
        <div className="panel muted">
          저장한 관심 공고가 없습니다. <Link href="/find">공고 찾기</Link>에서 공고 카드의 ☆ 버튼을 눌러 저장하세요.
        </div>
      )}
      <div className="notice-list">
        {rows.map((n) => (
          <section className="panel notice-card" key={n.notice_id}>
            <div className="card-head">
              <h2>
                <Link href={`/notices/${encodeURIComponent(n.notice_id)}`} title={`공고 번호 ${n.notice_id}`}>
                  {n.title}
                </Link>
              </h2>
              <span className="row" style={{ marginTop: 0 }}>
                <DdayBadge deadline={n.deadline} />
                <SaveStar compact notice={n} />
              </span>
            </div>
            <div className="meta">
              {n.organization ? `${n.organization} · ` : ""}마감 {n.deadline ?? "상시·미정"} · 출처 {SOURCE[n.source ?? ""] ?? n.source ?? "미상"} · 저장 {day(n.saved_at)}
            </div>
            <div className="row card-actions">
              <Link href={`/notices/${encodeURIComponent(n.notice_id)}`}>공고 상세</Link>
              <AskButton noticeId={n.notice_id} title={n.title} />
            </div>
          </section>
        ))}
      </div>
    </>
  );
}
