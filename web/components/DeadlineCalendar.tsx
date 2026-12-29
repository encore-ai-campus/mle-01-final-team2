"use client";
// 관심 공고 마감 캘린더(2026-12-16, 팀 검토 전). 달력에서 마감일마다 공고를 보이고, 표 파일(.csv)로 내보낸다. 2026-12-29부터 머리글 메뉴(/calendar)에 있다.
// 메일 알림(마이페이지 '메일 알림')과 화면 위 'D-7 임박' 안내는 그대로 두고, 한 달을 한눈에 보는 일만 맡는다.
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { dateKey, deadlineCsv, deadlineKey, googleCalendarUrl, groupByDeadline, monthItems, monthWeeks, saveFile, type CalendarNotice } from "@/lib/deadlineCalendar";
import { dDayText, dDayTone, daysLeft } from "@/lib/labels";
import { useSaved, type SavedNotice } from "@/lib/local";

const WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"];
const MAX_IN_CELL = 2;

/** 마감 전(오늘 마감 포함) 공고를 엑셀에서 열리는 표(.csv)로 내보낸다 */
export function ExportButton({ items }: { items: CalendarNotice[] }) {
  const dated = items.filter((n) => (daysLeft(n.deadline) ?? -1) >= 0);
  if (dated.length === 0) return null;
  return (
    <button
      type="button"
      title="마감 전 공고의 마감일·공고명·기관·주소를 엑셀에서 열리는 표로 받습니다"
      onClick={() => saveFile(new Blob([deadlineCsv(dated, window.location.origin)], { type: "text/csv;charset=utf-8" }), "지원각_관심공고_마감일.csv")}
    >
      엑셀 표로 내보내기(.csv)
    </button>
  );
}

function GoogleLink({ n }: { n: CalendarNotice }) {
  const [origin, setOrigin] = useState("");
  useEffect(() => setOrigin(window.location.origin), []);
  const href = origin ? googleCalendarUrl(n, origin) : null;
  return href ? (
    <a href={href} target="_blank" rel="noreferrer" className="cal-google" aria-label={`구글 캘린더에 넣기: ${n.title}`}>
      구글 캘린더에 넣기
    </a>
  ) : null;
}

/** 공고 상세의 '캘린더에 추가'. 파일을 내려받지 않고 지원각 캘린더(관심 공고)에 넣는다. 넣은 뒤에는 구글 캘린더로도 보낼 수 있다 */
export function CalendarAdd({ notice }: { notice: Omit<SavedNotice, "saved_at"> }) {
  const { isSaved, toggle } = useSaved();
  if (!deadlineKey(notice.deadline)) return null;
  if (!isSaved(notice.notice_id)) {
    return (
      <button type="button" onClick={() => toggle(notice)} title="관심 공고에 저장하고 마감 캘린더에 표시합니다">
        캘린더에 추가
      </button>
    );
  }
  return (
    <span className="cal-added">
      <Link href="/calendar" className="btn">
        캘린더에서 보기
      </Link>
      <GoogleLink n={notice} />
    </span>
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
        {undated.length > 0 ? ` · 상시·미정 ${undated.length}건은 날짜가 없어 달력에 없습니다` : ""}. 마감 전에 메일로 알려 드리려면{" "}
        <Link href="/my/alerts">메일 알림</Link>을 켜세요.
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
                {left != null && left >= 0 && <GoogleLink n={n} />}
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
