// 마감 캘린더(2026-12-16, 팀 검토 전): 관심 공고 마감일을 달력으로 보고, 캘린더 파일(.ics)로 내보낸다.
// 파일은 브라우저에서 만든다(서버 전송 없음). 구글 캘린더·아웃룩·애플 캘린더가 가져올 수 있는 RFC 5545 형식이다.

export type CalendarNotice = {
  notice_id: string;
  title: string;
  deadline: string | null;
  organization?: string | null;
  source?: string | null;
};

/** 마감일 문자열 → "YYYY-MM-DD". 날짜가 아니면(상시·미정) null */
export function deadlineKey(deadline: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(deadline ?? "");
  if (!m) return null;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  // 2026-02-30 같은 없는 날짜는 버린다
  return d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3] ? `${m[1]}-${m[2]}-${m[3]}` : null;
}

export const dateKey = (y: number, m: number, d: number) => `${y}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

/** 달력 한 달: 일요일부터 시작하는 주 목록. 칸은 그 달 날짜(1~31)이거나 빈칸(null) */
export function monthWeeks(year: number, month: number): (number | null)[][] {
  const first = new Date(Date.UTC(year, month, 1)).getUTCDay();
  const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  const cells: (number | null)[] = [...Array(first).fill(null), ...Array.from({ length: days }, (_, i) => i + 1)];
  while (cells.length % 7) cells.push(null);
  const weeks: (number | null)[][] = [];
  for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
  return weeks;
}

/** 마감일별로 묶는다. 날짜가 없는 공고는 undated로 */
export function groupByDeadline<T extends CalendarNotice>(items: T[]): { byDate: Map<string, T[]>; undated: T[] } {
  const byDate = new Map<string, T[]>();
  const undated: T[] = [];
  for (const n of items) {
    const k = deadlineKey(n.deadline);
    if (!k) {
      undated.push(n);
      continue;
    }
    const list = byDate.get(k) ?? [];
    list.push(n);
    byDate.set(k, list);
  }
  return { byDate, undated };
}

/** 그 달에 마감하는 공고(날짜순) */
export function monthItems<T extends CalendarNotice>(items: T[], year: number, month: number): T[] {
  const prefix = `${year}-${String(month + 1).padStart(2, "0")}-`;
  return items
    .filter((n) => deadlineKey(n.deadline)?.startsWith(prefix))
    .sort((a, b) => (deadlineKey(a.deadline) ?? "").localeCompare(deadlineKey(b.deadline) ?? "") || a.title.localeCompare(b.title));
}

// ---- 캘린더 파일(.ics) ----

/** TEXT 값 이스케이프(RFC 5545 3.3.11) */
export function icsText(s: string): string {
  return s.replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");
}

/** 한 줄이 75바이트를 넘으면 접는다(RFC 5545 3.1). 한글이 중간에서 잘리지 않게 글자 단위로 센다 */
export function foldLine(line: string): string {
  const enc = new TextEncoder();
  const out: string[] = [];
  let cur = "";
  let bytes = 0;
  for (const ch of line) {
    const b = enc.encode(ch).length;
    const limit = out.length === 0 ? 75 : 74; // 이어지는 줄은 앞의 공백 1바이트를 뺀다
    if (bytes + b > limit) {
      out.push(cur);
      cur = "";
      bytes = 0;
    }
    cur += ch;
    bytes += b;
  }
  out.push(cur);
  return out.join("\r\n ");
}

const compact = (key: string) => key.replace(/-/g, "");
function nextDay(key: string): string {
  const [y, m, d] = key.split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1, d + 1));
  return dateKey(t.getUTCFullYear(), t.getUTCMonth(), t.getUTCDate());
}
function stamp(now: Date): string {
  return now.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
}

/** 알림: 마감 N일 전 오전 9시. 종일 일정은 마감일 0시 기준이라 9시면 (N-1)일 15시간 전이다 */
export function alarmTrigger(daysBefore: number): string {
  if (daysBefore <= 0) return "PT9H"; // 마감 당일 오전 9시
  const hours = 24 * daysBefore - 9;
  const d = Math.floor(hours / 24);
  const h = hours % 24;
  return `-P${d ? `${d}D` : ""}T${h}H`;
}

export type IcsOptions = { origin: string; alarmDays?: number[]; now?: Date; calName?: string };

/** 마감일이 있는 공고만 종일 일정으로 만든다. 날짜 없는 공고는 빠진다 */
export function buildIcs(items: CalendarNotice[], opts: IcsOptions): string {
  const now = opts.now ?? new Date();
  const alarms = opts.alarmDays ?? [3, 1];
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//jiwongak//deadline-calendar//KO",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    `X-WR-CALNAME:${icsText(opts.calName ?? "지원각 관심 공고 마감")}`,
    "X-WR-TIMEZONE:Asia/Seoul",
  ];
  for (const n of items) {
    const key = deadlineKey(n.deadline);
    if (!key) continue;
    const url = `${opts.origin.replace(/\/$/, "")}/notices/${encodeURIComponent(n.notice_id)}`;
    const desc = [n.organization ? `기관: ${n.organization}` : "", `마감: ${key}`, `공고 보기: ${url}`].filter(Boolean).join("\n");
    lines.push(
      "BEGIN:VEVENT",
      `UID:${icsText(n.notice_id)}-deadline@jiwongak`,
      `DTSTAMP:${stamp(now)}`,
      `DTSTART;VALUE=DATE:${compact(key)}`,
      `DTEND;VALUE=DATE:${compact(nextDay(key))}`,
      `SUMMARY:${icsText(`[마감] ${n.title}`)}`,
      `DESCRIPTION:${icsText(desc)}`,
      `URL:${url}`,
      "TRANSP:TRANSPARENT",
    );
    for (const d of alarms) {
      lines.push(
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        `DESCRIPTION:${icsText(d > 0 ? `마감 ${d}일 전: ${n.title}` : `오늘 마감: ${n.title}`)}`,
        `TRIGGER:${alarmTrigger(d)}`,
        "END:VALARM",
      );
    }
    lines.push("END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return lines.map(foldLine).join("\r\n") + "\r\n";
}

/** 브라우저에서 .ics 파일을 내려받게 한다 */
export function downloadIcs(text: string, filename: string): void {
  const blob = new Blob([text], { type: "text/calendar;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
