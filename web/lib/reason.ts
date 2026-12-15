// 공고 카드의 '추천 이유' 한 줄(2026-12-03 사용자 결정, 팀 검토 전). 벤치마킹(지원금AI의 카드별 추천 이유)을 참고했다.
// 새 판정을 하지 않고, 규칙 평가기가 이미 낸 조건 결과·지역·검색어·마감만 사람 말로 묶는다(모델 없음).
import { ATTR } from "@/lib/labels";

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
  if (label && sido && label !== "전국" && label.split(/[·,\s]/).some((x) => x && sido.includes(x))) out.push(`${sido} 대상(구·군 범위는 원문 확인)`);
  else if (label === "전국") out.push("전국 대상");
  const q = (ctx.query ?? "").trim();
  if (q && r.score != null) out.push(`검색어 '${q.length > 12 ? `${q.slice(0, 12)}…` : q}' 관련`);
  // 마감은 카드 위 D-day 표시에 이미 있어 넣지 않는다. '자동 판정으로 걸린 조건 없음'도 거의 모든 카드에 똑같이 붙어 뺐다(2026-12-15)
  if (!sat.length && r.verdict === "ELIGIBLE") out.push("확인한 조건 모두 통과");
  return out;
}

/** 서버의 입력값 안내("입력한 소재지: 서울", "…로 입력했습니다")를 짧게 "내 입력 · 소재지: 서울"로. 미입력 안내는 그대로 */
export function hintText(h: string): string {
  if (/입력하지 않았/.test(h)) return h;
  const t = h.replace(/^입력한\s*/, "").replace(/(으로|로) 입력했습니다$/, "").replace(/(\d+)\.0(?!\d)/g, "$1");
  return `내 입력 · ${t}`;
}

/** 첨부 문서를 글자로 뽑다 깨진 문장(예: "업력연 DHE] ' 기 준 피보험자 +’ x")인지 어림한다. 깨졌으면 원문 대신 안내를 보인다 */
export function isGarbled(text: string): boolean {
  const t = text.trim();
  if (t.length < 12) return false;
  const odd = (t.match(/[^\uAC00-\uD7A3A-Za-z0-9\s.,·()\[\]「」『』<>\-~%:/'"‘’“”!?※○●□■◦·ㆍ]/g) ?? []).length;
  const toks = t.split(/\s+/).filter(Boolean);
  const singles = toks.filter((x) => /^[\uAC00-\uD7A3]$/.test(x)).length;
  const latinInKo = /[\uAC00-\uD7A3][A-Z]{2,}|[A-Z]{2,}\]/.test(t);
  return odd / t.length > 0.08 || (toks.length >= 6 && singles / toks.length > 0.35) || (latinInKo && odd > 0);
}
