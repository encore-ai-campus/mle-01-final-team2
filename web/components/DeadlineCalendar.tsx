"use client";
// 관심 공고 마감 캘린더(2026-12-16, 팀 검토 전). 달력에서 마감일마다 공고를 보이고, 캘린더 파일(.ics)로 내보낸다.
// 메일 알림(마이페이지 '마감 알림')과 화면 위 'D-7 임박' 안내는 그대로 두고, 한 달을 한눈에 보는 일만 맡는다.
import Link from "next/link";
import { useMemo, useState } from "react";

import { buildIcs, dateKey, downloadIcs, groupByDeadline, monthItems, monthWeeks, type CalendarNotice } from "@/lib/deadlineCalendar";
import { dDayText, dDayTone, daysLeft } from "@/lib/labels";

const WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"];
const MAX_IN_CELL = 2;

export function IcsButton({ items, filename, label }: { items: CalendarNotice[]; filename: string; label: string }) {
  // 마감 전(오늘 마감 포함) 공고만 내보낸다
  const dated = items.filter((n) => {
    const d = daysLeft(n.deadline);
    return d != null && d >= 0;
  });
  if (dated.length === 0) return null;
  return (
    <button
      type="button"
      title="구글 캘린더·아웃룩·애플 캘린더에서 가져오면 마감 3일 전과 1일 전 오전 9시에 알림이 울립니다"
      onClick={() => downloadIcs(buildIcs(dated, { origin: window.location.origin }), filename)}
    >
      {label}
    </button>
  );
}

export default function DeadlineCalendar({ items, now = new Date() }: { items: CalendarNotice[]; now?: Date }) {
  const [ym, setYm] = useState<[number, number]>([now.getFullYear(), now.getMonth()]);
  const [year, month] = ym;
  const { byDate, undated } = useMemo(() => groupByDeadline(items), [items]);
  const weeks = useMemo(() => monthWeeks(year, month), [year, month]);
  const list = useMemo(() => monthItems(items, year, month), [items, year, month]);
  const todayKey = dateKey(now.getFullYear(), now.getMonth(), now.getDate());
  const upcoming = items.filter((n) => {
    const d = daysLeft(n.deadline, null, now);
    return d != null && d >= 0;
  }).length;
  const move = (step: number) => {
    const t = new Date(year, month + step, 1);
    setYm([t.getFullYear(), t.getMonth()]);
  };

  return (
    <section className="panel deadline-cal" aria-label="관심 공고 마감 캘린더">
      <div className="cal-head">
        <div className="cal-nav">
          <button type="button" className="link" onClick={() => move(-1)} aria-label="이전 달">
            ‹
          </button>
          <strong aria-live="polite">
            {year}년 {month + 1}월
          </strong>
          <button type="button" className="link" onClick={() => move(1)} aria-label="다음 달">
            ›
          </button>
          {(year !== now.getFullYear() || month !== now.getMonth()) && (
            <button type="button" className="link" onClick={() => setYm([now.getFullYear(), now.getMonth()])}>
              이번 달
            </button>
          )}
        </div>
      </div>
      <p className="muted cal-note">
        마감 전 공고 {upcoming}건 · 이 달 마감 {list.length}건
        {undated.length > 0 ? ` · 상시·미정 ${undated.length}건은 날짜가 없어 달력에 없습니다` : ""}. 내보낸 파일을 구글 캘린더·아웃룩에서
        가져오면 마감 3일 전과 1일 전 오전 9시에 알림이 울립니다.
      </p>

      <table className="cal-grid">
        <thead>
          <tr>
            {WEEKDAYS.map((w) => (
              <th key={w} scope="col">
                {w}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {weeks.map((wk, i) => (
            <tr key={i}>
              {wk.map((d, j) => {
                if (d == null) return <td key={j} className="cal-empty" />;
                const key = dateKey(year, month, d);
                const due = byDate.get(key) ?? [];
                return (
                  <td key={j} className={`${key === todayKey ? "cal-today" : ""}${due.length ? " cal-has" : ""}`}>
                    <span className="cal-day">{d}</span>
                    {due.slice(0, MAX_IN_CELL).map((n) => {
                      const left = daysLeft(n.deadline, null, now);
                      return (
                        <Link
                          key={n.notice_id}
                          href={`/notices/${encodeURIComponent(n.notice_id)}`}
                          className={`cal-item ${left != null ? dDayTone(left) : ""}`}
                          title={n.title}
                        >
                          {n.title}
                        </Link>
                      );
                    })}
                    {due.length > MAX_IN_CELL && <span className="cal-more">+{due.length - MAX_IN_CELL}건</span>}
                    {due.length > 0 && (
                      <span className="cal-dot" aria-hidden="true">
                        {due.length}
                      </span>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>

      {list.length > 0 ? (
        <ol className="cal-list" aria-label={`${month + 1}월 마감 공고`}>
          {list.map((n) => {
            const left = daysLeft(n.deadline, null, now);
            return (
              <li key={n.notice_id}>
                <span className="cal-date">{n.deadline?.slice(5, 10).replace("-", ".")}</span>
                {left != null && <span className={`dday ${dDayTone(left)}`}>{dDayText(left)}</span>}
                <Link href={`/notices/${encodeURIComponent(n.notice_id)}`}>{n.title}</Link>
                {n.organization ? <span className="muted"> · {n.organization}</span> : null}
              </li>
            );
          })}
        </ol>
      ) : (
        <p className="muted">이 달에 마감하는 관심 공고가 없습니다.</p>
      )}
    </section>
  );
}
