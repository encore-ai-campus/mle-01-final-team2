// 받은 알림 메일 이력을 메일 한 통씩 묶는다. 같은 메일에 든 것은 서버 기록의 sent_at이 같다(tools/send_alerts.py)
export type Kind = "DEADLINE" | "NEW_NOTICE" | "DOC_RENEW";
export type Delivery = { kind: Kind; notice_id: string | null; title: string | null; deadline: string | null; sent_at: string; status: "SENT" | "FAILED" };
export type Mail = { sent_at: string; when: string; summary: string; failed: boolean; groups: { kind: Kind; items: Delivery[] }[] };

export const KIND_LABEL: Record<Kind, string> = { DEADLINE: "관심 공고 마감 임박", NEW_NOTICE: "새 공고 추천", DOC_RENEW: "서류 갱신" };
const KINDS: Kind[] = ["DEADLINE", "NEW_NOTICE", "DOC_RENEW"];

const when = (at: string) =>
  new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", year: "numeric", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" }).format(new Date(at));

/** 새것부터. 실패한 묶음은 보낸 묶음과 섞지 않는다 */
export function groupMails(items: Delivery[]): Mail[] {
  const by = new Map<string, Delivery[]>();
  for (const x of items) {
    const k = `${x.sent_at}|${x.status}`;
    by.set(k, [...(by.get(k) ?? []), x]);
  }
  return [...by.values()]
    .sort((a, b) => Date.parse(b[0].sent_at) - Date.parse(a[0].sent_at))
    .map((xs) => {
      const groups = KINDS.map((kind) => ({ kind, items: xs.filter((x) => x.kind === kind) })).filter((g) => g.items.length > 0);
      return { sent_at: `${xs[0].sent_at}|${xs[0].status}`, when: when(xs[0].sent_at), failed: xs[0].status === "FAILED", groups, summary: groups.map((g) => `${KIND_LABEL[g.kind]} ${g.items.length}건`).join(" · ") };
    });
}
