// 공고 상세 '한눈에 보기' 카드(2026-12-03 사용자 결정, 팀 검토 전. 벤치마킹: 지원금AI 요약 분석, 고지원 최대 지원금·자부담).
// 모델 없이 원문 구역 글에서 규칙으로 뽑는다. 못 찾으면 비우고 화면은 '원문 확인'으로 둔다(지어내지 않는다).

const UNIT: Record<string, number> = { 억: 100_000_000, 천만: 10_000_000, 백만: 1_000_000, 만: 10_000, "": 1 };
// '2억원', '5,000만원', '3천만 원', '1억 5천만원', '30,000,000원'
const MONEY = /(\d[\d,]*(?:\.\d+)?)\s*(억|천만|백만|만)?\s*(?:(\d[\d,]*)\s*(천만|백만|만))?\s*원/g;

export type Amount = { text: string; won: number };

/** 글에서 가장 큰 금액 하나. 1만 원 미만(수수료·단가)과 1조 원 이상(사업 총예산 오인)은 버린다 */
export function maxAmount(text: string): Amount | null {
  let best: Amount | null = null;
  for (const m of text.matchAll(MONEY)) {
    const a = Number(m[1].replace(/,/g, "")) * UNIT[m[2] ?? ""];
    const b = m[3] ? Number(m[3].replace(/,/g, "")) * UNIT[m[4] ?? ""] : 0;
    const won = a + b;
    if (!Number.isFinite(won) || won < 10_000 || won >= 1e12) continue;
    if (!best || won > best.won) best = { text: m[0].replace(/\s+/g, " ").trim(), won };
  }
  return best;
}

/** '자부담 20%', '자기부담금 10% 이상' 같은 비율. 없으면 null */
export function selfPay(text: string): string | null {
  const m = text.match(/(자부담|자기\s*부담(?:금)?|본인\s*부담(?:금)?)[^\n%]{0,25}?(\d{1,3}(?:\.\d+)?)\s*%/);
  return m ? `${m[2]}%` : null;
}

/** 첨부 추출 글의 쪽 구분 표시('=== p.3 ===')를 지운다. 화면에 보일 글이 아니다 */
export const stripPageMarks = (text: string) => text.replace(/={2,}\s*p\.?\s*\d+\s*={2,}/gi, " ");

/** 원문 구역 글의 첫 의미 있는 줄(머리 번호·기호를 떼고 최대 n자) */
export function firstLine(text: string, n = 90, skip?: RegExp): string | null {
  for (const raw of stripPageMarks(text).split(/\n+/)) {
    const line = raw
      .replace(/^[\s\-–•·※☞○●□■▶>#*]+/, "")
      .replace(/^(\d{1,2}|[가-하])\s*[.)]\s*/, "")
      .replace(/\s+/g, " ")
      .trim();
    if (skip?.test(line)) continue;
    if (line.length >= 6 && !/^\|/.test(line)) return line.length > n ? `${line.slice(0, n)}…` : line;
  }
  return null;
}

type Sec = { section: string; text: string };
const base = (k: string) => k.split("@")[0].replace(/_\d+$/, "");
export const BENEFIT = new Set(["support_details", "att_benefit"]);
export const METHOD = new Set(["apply_method", "att_method"]);

// 구역 제목 줄('4 신청 방법 및 제출서류', '신청방법')은 내용이 아니라 건너뛴다(2026-12-05 운영 시험)
const METHOD_HEADING = /^(\d{1,2}\s*[.)]?\s*)?(신청|접수|제출)\s*(방법|절차|서류)[\s및·,/]*((신청|접수|제출)?\s*(방법|절차|서류))?\s*[:：]?$/;

// '멘토링 개요', '지원 내용' 같은 구역 제목 줄은 지원 규모가 아니다(2026-12-27 브라우저 시험). 낱말 몇 개 뒤에 제목 말로 끝나는 짧은 줄만 건너뛴다
const BENEFIT_HEADING = /^(\d{1,2}\s*[.)]?\s*)?[<\[【(]?\s*([가-힣A-Za-z·/]+\s*(및\s*)?){0,3}(개요|내용|사항|안내|규모|혜택|목적|구성)\s*[>\]】)]?\s*[:：]?$/;

export function noticeSummary(sections: Sec[]) {
  const pick = (keys: Set<string>) => sections.filter((s) => keys.has(base(s.section))).map((s) => s.text).join("\n");
  const benefit = pick(BENEFIT);
  const all = sections.map((s) => s.text).join("\n");
  return {
    amount: maxAmount(benefit) ?? null,
    selfPay: selfPay(benefit) ?? selfPay(all),
    benefitLine: firstLine(benefit, 90, BENEFIT_HEADING),
    method: firstLine(pick(METHOD), 90, METHOD_HEADING),
  };
}
