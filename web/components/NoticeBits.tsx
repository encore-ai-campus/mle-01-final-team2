"use client";
// 공고 카드·상세가 같이 쓰는 작은 조각: 관심 공고 별(★), D-day 배지, 새 공고 배지, 관심 공고 마감 알림 배너.
// 관심 공고는 로그인하면 내 계정(서버), 아니면 이 기기 브라우저에 저장한다(lib/local.ts).
import Link from "next/link";
import { useEffect, useState } from "react";

import { dDayText, dDayTone, daysLeft, pastYear } from "@/lib/labels";
import { stageOf, useApplyStages } from "@/lib/applyStage";
import { useSaved, type SavedNotice } from "@/lib/local";

export function SaveStar({ notice, compact = false }: { notice: Omit<SavedNotice, "saved_at">; compact?: boolean }) {
  const { isSaved, toggle, mode } = useSaved();
  const on = isSaved(notice.notice_id);
  const label = on ? "관심 공고에서 빼기" : "관심 공고에 저장";
  return (
    <button
      type="button"
      className={`star ${on ? "on" : ""}`}
      aria-pressed={on}
      aria-label={`${label}: ${notice.title}`}
      title={`${label}(${mode === "server" ? "내 계정에 저장" : "이 기기 브라우저에만 저장"})`}
      onClick={() => toggle(notice)}
    >
      <span aria-hidden="true">{on ? "★" : "☆"}</span>
      {!compact && <span className="star-text">{on ? "관심 공고" : "관심"}</span>}
    </button>
  );
}

export function DdayBadge({ deadline, dDay }: { deadline: string | null | undefined; dDay?: number | null }) {
  const d = daysLeft(deadline, dDay);
  if (d == null) return null;
  return (
    <span className={`dday ${dDayTone(d)}`} title={deadline ? `마감 ${deadline}` : undefined}>
      {dDayText(d)}
    </span>
  );
}

// 전 시도 태그지만 다른 시도 사업일 수 있어 뒤로 보낸 공고(백엔드 maybe_other_region). 판정은 그대로다
export function MaybeRegionNote({ sido }: { sido: string }) {
  return (
    <div className="muted" role="note">
      ⚠ {sido} 지역 사업일 수 있습니다. 내 지역에서 신청할 수 있는지 공고 원문에서 확인하세요.
    </div>
  );
}

// 지난해 공고인데 마감일이 없어 모집 중으로 남은 것(2027-01-02). 목록에서는 올해 공고 뒤로 간다
export function PastYearNote({ title, deadline }: { title: string | null | undefined; deadline: string | null | undefined }) {
  if (!pastYear(title, deadline)) return null;
  return (
    <div className="muted" role="note">
      ⚠ 지난해 공고입니다. 아직 신청을 받는지 공고 원문이나 주관 기관에 확인하세요.
    </div>
  );
}

export function NewBadge() {
  return (
    <span className="new-badge" title="지난 방문 뒤에 올라온 공고">
      새 공고
    </span>
  );
}

const DISMISS_KEY = "jiwongak.reminderDismissed.v1";

/** 관심 공고 중 마감이 7일 이내(D-7·D-3·D-1 포함)인 것을 알린다. 이미 낸 공고(제출 완료·선정·미선정)는 뺀다. 닫으면 이 탭에서는 다시 띄우지 않는다 */
export function DeadlineReminder() {
  const { saved } = useSaved();
  const { map } = useApplyStages();
  const [hidden, setHidden] = useState(true);
  useEffect(() => {
    try {
      setHidden(sessionStorage.getItem(DISMISS_KEY) === "1");
    } catch {
      setHidden(false);
    }
  }, []);
  const soon = saved
    .filter((n) => ["saved", "preparing"].includes(stageOf(map, n.notice_id)))
    .map((n) => ({ n, d: daysLeft(n.deadline) }))
    .filter((x): x is { n: SavedNotice; d: number } => x.d != null && x.d >= 0 && x.d <= 7)
    .sort((a, b) => a.d - b.d);
  if (hidden || soon.length === 0) return null;
  return (
    <div className="banner reminder" role="status">
      <strong>관심 공고 마감 임박 {soon.length}건</strong>
      <ul>
        {soon.slice(0, 5).map(({ n, d }) => (
          <li key={n.notice_id}>
            <span className={`dday ${dDayTone(d)}`}>{dDayText(d)}</span>{" "}
            <Link href={`/notices/${encodeURIComponent(n.notice_id)}`}>{n.title}</Link>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="link"
        onClick={() => {
          setHidden(true);
          try {
            sessionStorage.setItem(DISMISS_KEY, "1");
          } catch {
            /* 이번 화면에서만 닫는다 */
          }
        }}
      >
        닫기
      </button>
    </div>
  );
}
