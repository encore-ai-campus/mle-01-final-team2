// 공고 카드의 '추천 이유' 한 줄(2026-12-03 사용자 결정, 팀 검토 전). 벤치마킹(지원금AI의 카드별 추천 이유)을 참고했다.
// 새 판정을 하지 않고, 규칙 평가기가 이미 낸 조건 결과·지역·검색어·마감만 사람 말로 묶는다(모델 없음).
import { ATTR, daysLeft } from "@/lib/labels";

type Cond = { attribute: string; status: string; strength: string };
export type ReasonInput = {
  verdict: string;
  conditions: Cond[];
  region_label?: string | null;
  score?: number | null;
  deadline?: string | null;
  d_day?: number | null;
};

/** 추천 이유 조각(앞쪽이 더 중요). 조건 미충족 공고는 빈 목록 */
export function reasonParts(r: ReasonInput, ctx: { userSido?: string | null; query?: string } = {}): string[] {
  if (r.verdict === "NOT_ELIGIBLE") return [];
  const out: string[] = [];
  const sat = [...new Set(r.conditions.filter((c) => c.status === "SATISFIED").map((c) => ATTR[c.attribute] ?? c.attribute))];
  if (sat.length) out.push(`${sat.slice(0, 3).join("·")} 조건 충족`);
  const label = (r.region_label ?? "").trim();
  const sido = (ctx.userSido ?? "").trim();
  if (label && sido && label !== "전국" && label.split(/[·,\s]/).some((x) => x && sido.includes(x))) out.push(`${sido} 대상 공고(시·군·구 범위는 원문 확인)`);
  else if (label === "전국") out.push("전국 대상");
  const q = (ctx.query ?? "").trim();
  if (q && r.score != null) out.push(`검색어 '${q.length > 12 ? `${q.slice(0, 12)}…` : q}' 관련`);
  const d = daysLeft(r.deadline, r.d_day);
  if (d != null && d >= 0 && d <= 7) out.push(d === 0 ? "오늘 마감" : `마감 D-${d}`);
  if (!sat.length && r.verdict === "NEEDS_CHECK") out.push("자동 판정으로 걸린 조건 없음 · 세부 대상·자격은 원문 확인");
  if (!sat.length && r.verdict === "ELIGIBLE") out.push("확인한 조건 모두 통과");
  return out;
}
