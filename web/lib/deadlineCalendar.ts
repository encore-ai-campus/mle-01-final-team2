// 마감 캘린더(2026-12-16, 팀 검토 전): 관심 공고 마감일을 달력으로 보고, 표 파일(.csv)로 내보낸다.
// 파일은 브라우저에서 만든다(서버 전송 없음). 2026-12-29 멘토링: 바로 열리지 않던 .ics 대신 엑셀에서 열리는 .csv로 바꾸고,
// 내 캘린더에는 파일 없이 구글 캘린더 일정 만들기 화면으로 넣는다(팀 검토 전).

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

const compact = (key: string) => key.replace(/-/g, "");
function nextDay(key: string): string {
  const [y, m, d] = key.split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1, d + 1));
  return dateKey(t.getUTCFullYear(), t.getUTCMonth(), t.getUTCDate());
}
const noticeUrl = (origin: string, id: string) => `${origin.replace(/\/$/, "")}/notices/${encodeURIComponent(id)}`;

/** 구글 캘린더 '일정 만들기' 화면 주소(종일 일정). 저장은 사용자가 그 화면에서 누른다. 날짜가 없으면 null */
export function googleCalendarUrl(n: CalendarNotice, origin: string): string | null {
  const key = deadlineKey(n.deadline);
  if (!key) return null;
  const q = new URLSearchParams({
    action: "TEMPLATE",
    text: `[마감] ${n.title}`,
    dates: `${compact(key)}/${compact(nextDay(key))}`,
    details: [n.organization ? `기관: ${n.organization}` : "", `공고 보기: ${noticeUrl(origin, n.notice_id)}`].filter(Boolean).join("\n"),
  });
  return `https://calendar.google.com/calendar/render?${q}`;
}

/** CSV 한 칸. 엑셀이 수식으로 읽는 글자(= + - @)로 시작하면 앞에 작은따옴표를 붙인다 */
export function csvCell(v: string): string {
  const s = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** 마감일이 있는 공고를 마감일 순서로. 맨 앞 BOM은 엑셀이 한글을 깨뜨리지 않게 한다 */
export function deadlineCsv(items: CalendarNotice[], origin: string): string {
  const rows = items
    .map((n) => ({ n, key: deadlineKey(n.deadline) }))
    .filter((x): x is { n: CalendarNotice; key: string } => x.key != null)
    .sort((a, b) => a.key.localeCompare(b.key) || a.n.title.localeCompare(b.n.title))
    .map(({ n, key }) => [key, n.title, n.organization ?? "", noticeUrl(origin, n.notice_id)]);
  return `\uFEFF${[["마감일", "공고명", "기관", "공고 주소"], ...rows].map((r) => r.map(csvCell).join(",")).join("\r\n")}\r\n`;
}

/** 브라우저에서 만든 파일을 내려받게 한다 */
export function saveFile(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
