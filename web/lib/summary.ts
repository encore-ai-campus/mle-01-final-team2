// 공고 상세 '한눈에 보기'. 모델 호출 없이 정리층 원문 구역에서 근거 구절을 고른다.
const base = (key: string) => key.split("@")[0].replace(/_\d+$/, "");
const MONEY_OR_RATE = /\d[\d,]*(?:\.\d+)?\s*(?:억|천만|백만|만)?\s*원|\d+(?:\.\d+)?\s*%/;
const AMOUNT_CONTEXT = /지원|사업비|예산|기업|업체|개소|과제|팀|한도|융자|대출|이차보전|출연금|보조|자부담|매칭|지원율|지원\s*비율/;
const PURPOSE_KEYS = new Set(["title_summary", "title_body", "overview", "purpose", "att_overview", "att_purpose"]);
const BENEFIT_KEYS = new Set(["support_details", "att_benefit"]);
const ELIGIBILITY_KEYS = new Set(["eligibility_api", "att_eligibility", "att_exclusion"]);
const PERIOD_KEYS = new Set(["att_period", "apply_method", "att_method"]);
const METHOD_KEYS = new Set(["apply_method", "att_method"]);
const PREPARATION_KEYS = new Set(["apply_method", "att_method", "att_documents", "att_apply"]);

export type AmountKind = "enterprise_cap" | "fixed" | "range" | "program_budget" | "sector_cap" | "rate_or_match" | "loan" | "unclassified";
export type SummaryEvidence = { chunk_id?: string; section: string; origin?: string; text: string; amountKind?: AmountKind; supportKind?: "non_cash" };
export type SummaryStatus = "found" | "not_found" | "attachment_unavailable" | "source_unknown" | "structured" | "needs_confirmation";
export type SummaryField = { status: SummaryStatus; evidence: SummaryEvidence[] };
export type SelectionResultKind = "date" | "expected" | "method_only";
export type SelectionResultField = SummaryField & { kind?: SelectionResultKind };
export type SummaryAttachments = {
  count?: number | null;
  text_extracted?: number | boolean | null;
  preview_only?: number | boolean | null;
  note?: string | null;
} | null;
export type SummaryPeriodMetadata = {
  application_start?: string | null;
  application_end?: string | null;
  deadline?: string | null;
  period_status?: string | null;
} | null;
export type NoticeSummary = {
  purpose: SummaryField;
  support: SummaryField;
  amountField: SummaryField;
  selfPayField: SummaryField;
  eligibility: SummaryField;
  period: SummaryField;
  selectionResult: SelectionResultField;
  applicationMethod: SummaryField;
  preparation: SummaryField;
  attachmentNote: string | null;
  // Existing callers use these short display values. The detailed UI uses evidence-bearing fields above.
  benefitLine: string | null;
  method: string | null;
  selfPay: string | null;
};

const UNIT: Record<string, number> = { 억: 100_000_000, 천만: 10_000_000, 백만: 1_000_000, 만: 10_000, "": 1 };
const MONEY = /(\d[\d,]*(?:\.\d+)?)\s*(억|천만|백만|만)?\s*(?:(\d[\d,]*)\s*(천만|백만|만))?\s*원/g;
const BENEFIT_HEADING = /^(\d{1,2}\s*[.)]?\s*)?[<\[【(]?\s*([가-힣A-Za-z·/]+\s*(및\s*)?){0,3}(개요|내용|사항|안내|규모|혜택|목적|구성)\s*[>\]】)]?\s*[:：]?$/;
const METHOD_HEADING = /^(\d{1,2}\s*[.)]?\s*)?(신청|접수|제출)\s*(방법|절차|서류)[\s및·,/]*((신청|접수|제출)?\s*(방법|절차|서류))?\s*[:：]?$/;

export type Amount = { text: string; won: number };
/** Legacy parser retained for callers that need a rough sort value; the glance UI never treats it as a confirmed grant. */
export function maxAmount(text: string): Amount | null {
  let best: Amount | null = null;
  for (const match of text.matchAll(MONEY)) {
    const won = Number(match[1].replace(/,/g, "")) * UNIT[match[2] ?? ""] + (match[3] ? Number(match[3].replace(/,/g, "")) * UNIT[match[4] ?? ""] : 0);
    if (!Number.isFinite(won) || won < 10_000 || won >= 1e12) continue;
    if (!best || won > best.won) best = { text: match[0].replace(/\s+/g, " ").trim(), won };
  }
  return best;
}
export function selfPay(text: string): string | null {
  const match = text.match(/(자부담|자기\s*부담(?:금)?|본인\s*부담(?:금)?)[^\n%]{0,25}?(\d{1,3}(?:\.\d+)?)\s*%/);
  return match ? `${match[2]}%` : null;
}
export const stripPageMarks = (text: string) => text.replace(/={2,}\s*p\.?\s*\d+\s*={2,}/gi, " ");
export function firstLine(text: string, n = 90, skip?: RegExp): string | null {
  for (const raw of stripPageMarks(text).split(/\n+/)) {
    const line = raw.replace(/^[\s\-–•·※☞○●□■▶>#*]+/, "").replace(/^(\d{1,2}|[가-하])\s*[.)]\s*/, "").replace(/\s+/g, " ").trim();
    if (skip?.test(line)) continue;
    if (line.length >= 6 && !/^\|/.test(line)) return line.length > n ? `${line.slice(0, n)}…` : line;
  }
  return null;
}

const countValue = (value: number | boolean | null | undefined): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : typeof value === "boolean" ? Number(value) : null;

function attachmentState(attachments: SummaryAttachments): { gap: boolean; known: boolean; note: string | null } {
  if (!attachments) return { gap: false, known: false, note: null };
  const count = countValue(attachments.count);
  const extracted = countValue(attachments.text_extracted);
  const preview = countValue(attachments.preview_only) ?? 0;
  if (count == null) {
    const unavailable = extracted === 0 || !!attachments.note;
    return {
      gap: unavailable || preview > 0,
      known: unavailable || preview > 0,
      note: unavailable ? "첨부 원문을 가져오지 못했거나 추출하지 못했습니다." : preview > 0 ? "첨부 일부는 미리보기만 가능합니다." : null,
    };
  }
  const extractedCount = extracted ?? 0;
  const gap = count > extractedCount || preview > 0;
  return {
    gap,
    known: true,
    note: gap ? `첨부 ${Math.min(extractedCount, count)}/${count}건 텍스트 추출 · 나머지 원문 확인 필요` : null,
  };
}

function lines(sections: SummaryEvidence[], keys: Set<string>): SummaryEvidence[] {
  const found: SummaryEvidence[] = [];
  for (const section of sections) {
    if (!keys.has(base(section.section))) continue;
    const pieces = section.text.replace(/={2,}\s*p\.?\s*\d+\s*={2,}/gi, " ").split(/\n+/);
    for (const raw of pieces) {
      const text = raw.replace(/^[\s\-–•·※☞○●□■▶>#*]+/, "").replace(/^(\d{1,2}|[가-하])\s*[.)]\s*/, "").replace(/\s+/g, " ").trim();
      if (text.length < 7 || /^\|/.test(text)) continue;
      found.push({ ...section, text });
    }
  }
  return found;
}

function unique(items: SummaryEvidence[], limit: number): SummaryEvidence[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const key = `${item.chunk_id ?? item.section}\u0000${item.text}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, limit);
}

function ranked(items: SummaryEvidence[], signals: RegExp[], limit: number): SummaryEvidence[] {
  return unique(items.map((item, index) => ({ item, index, score: signals.reduce((total, re) => total + Number(re.test(item.text)), 0) }))
    .filter((row) => row.score > 0)
    .sort((a, b) => b.score - a.score || a.index - b.index)
    .map((row) => row.item), limit);
}

function field(evidence: SummaryEvidence[], attachments: ReturnType<typeof attachmentState>): SummaryField {
  if (evidence.length) return { status: "found", evidence };
  if (attachments.gap) return { status: "attachment_unavailable", evidence: [] };
  return { status: attachments.known ? "not_found" : "source_unknown", evidence: [] };
}

const PERIOD_EXCLUSION = /공고\s*기간|신청\s*방법|접수\s*방법|접수처|문의|연락처|전화|☎|선정|발표|평가|협약|사업\s*수행|수행\s*기간|연구\s*기간|개발\s*기간/;
const PERIOD_EXPLICIT = /(?:접수|신청|모집|공모)\s*(?:기간|일정|기한|마감|시작|종료)|상시\s*(?:모집|접수|신청)|(?:예산|재원)\s*소진\s*시|수시\s*(?:모집|접수|신청)/;
const PERIOD_DATE = /(?:20\d{2}\s*[.\-/년]\s*\d{1,2}(?:\s*[.\-/월]\s*\d{1,2}\s*일?)?|\d{1,2}\s*[.\-/월]\s*\d{1,2}\s*일?)(?:\s*(?:\([^)]*\))?\s*(?:~|∼|부터|–|-|까지)\s*(?:20\d{2}\s*[.\-/년]\s*)?\d{1,2}(?:\s*[.\-/월]\s*\d{1,2}\s*일?)?)?/;
function periodEvidence(items: SummaryEvidence[]): SummaryEvidence[] {
  const matched = unique(items.filter((x) => {
    if (PERIOD_EXCLUSION.test(x.text)) return false;
    const isDate = PERIOD_DATE.test(x.text);
    const isOpenEnded = /상시\s*(?:모집|접수|신청)|(?:예산|재원|지원금)\s*소진\s*시(?:까지)?|수시\s*(?:모집|접수|신청)|(?:접수|신청|모집).*별도\s*공지|목표\s*(?:기업수|인원|수량).{0,20}(?:도달|마감)|모집\s*완료\s*시(?:까지)?|선착순\s*마감/.test(x.text);
    return isOpenEnded || (isDate && (base(x.section) === "att_period" || PERIOD_EXPLICIT.test(x.text)));
  }), 8);
  const seen = new Set<string>();
  return matched.filter((x) => {
    const key = x.text.replace(/\s+/g, " ").trim();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 5);
}

function classifyAmount(text: string): AmountKind {
  if (/자부담|매칭|지원율|지원\s*비율|보조율|부담률/.test(text) && /%/.test(text)) return "rate_or_match";
  if (/지원\s*규모/.test(text) && /가정|가구|인당|1인/.test(text) && /최대|한도/.test(text)) return "unclassified";
  if (/총\s*사업비|총\s*예산|지원\s*규모|지원\s*예산|예산액|사업비.{0,10}총/.test(text)) return "program_budget";
  if (/융자|대출|이차보전|이자차액보전|이자\s*지원/.test(text)) return "loan";
  if (/정액/.test(text)) return "fixed";
  if (/분야|사업별|유형별|트랙별/.test(text) && /한도|최대|지원금|개소당|과제당/.test(text)) return "sector_cap";
  if (/^\([^)]*(?:시설|노지|체험|가공|기타|과제|유형|분야|트랙)[^)]*\)/.test(text) && /개소당|과제당|한도|최대/.test(text)) return "sector_cap";
  if (/(?:기업|업체|개소|과제|팀)\s*당|기업별|업체별|일반업체|우대업체/.test(text)) return "enterprise_cap";
  if (/%/.test(text) && /한도|금액|공급가액|투자금액|소비액/.test(text)) return "rate_or_match";
  if (/%/.test(text) && /지원|보조/.test(text)) return "rate_or_match";
  if (/최저|최대|부터|까지|~|∼|범위|내외/.test(text) && MONEY_OR_RATE.test(text)) return "range";
  return "unclassified";
}

const AMOUNT_EXCLUSION = /투자유치\s*실적|매출\s*(?:실적|액\s*기준|기준)|누적\s*(?:투자|매출)|수수료|평가\s*수수료|자격\s*(?:기준|요건)|신청\s*(?:자격|조건)|지원\s*조건|업력\s*기준|인건비.*예산|예산.*초과할\s*수\s*없|\d[\d,.]*(?:억|천만|백만|만)?\s*원?\s*(?:초과|이하|이상|미만)\s*(?:중소기업|기업|업체)|중소기업.{0,50}\d[\d,.]*(?:억|천만|백만|만)?\s*원?.{0,30}(?:초과|이하|이상|미만)/;
function amountEvidence(items: SummaryEvidence[]): SummaryEvidence[] {
  return unique(items.filter((x) => MONEY_OR_RATE.test(x.text) && AMOUNT_CONTEXT.test(x.text) && !AMOUNT_EXCLUSION.test(x.text))
    .map((x) => ({ ...x, amountKind: classifyAmount(x.text) })), 5);
}

const RESULT_DATE = /(?:20\d{2}\s*년\s*)?\d{1,2}\s*월\s*\d{1,2}\s*일|20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}|(?<!\d)\d{1,2}\s*[.]\s*\d{1,2}(?!\d)/;
const RESULT_APPROXIMATE = /(?:20\d{2}\s*년\s*)?\d{1,2}\s*월\s*(?:초|중순|중|말|경)|(?:20\d{2}\s*년\s*)?\d{1,2}\s*월\s*중/;
const RESULT_CUE = /선정|선발|합격|결과/;
const RESULT_ANNOUNCE = /발표|통보|안내|연락/;
const RESULT_OLD_CONTEXT = /전년도|지난\s*(?:사업|기수|연도)|과거\s*(?:사업|기수|실적)|기존\s*사업\s*(?:선정|결과)/;
const RESULT_FIRST_STAGE = /1\s*차|서류\s*평가|서면\s*평가/;
const RESULT_FINAL = /최종\s*(?:선정|합격|결과)|최종합격자/;
function selectionResultField(sections: SummaryEvidence[], attachments: ReturnType<typeof attachmentState>): SelectionResultField {
  const keys = new Set(sections.map((x) => base(x.section)));
  const all = lines(sections, keys);
  const candidates: SummaryEvidence[] = [];
  let staged = false;
  for (let i = 0; i < all.length; i += 1) {
    const line = all[i];
    if (!RESULT_CUE.test(line.text) || !RESULT_ANNOUNCE.test(line.text) || RESULT_OLD_CONTEXT.test(line.text)) continue;
    if (/결과\s*발표\s*후.{0,40}(?:일정|안내)|선정\s*발표\s*이후/.test(line.text)) continue;
    const final = RESULT_FINAL.test(line.text);
    if (RESULT_FIRST_STAGE.test(line.text) && !final) continue;
    if (/접수\s*마감|신청\s*마감|접수기간|신청기간/.test(line.text)) staged = true;
    if (/2\s*차|3\s*차|추가\s*모집|복수\s*차수/.test(line.text) && !final) staged = true;
    if (/면접|협약|사업\s*수행/.test(line.text) && !final) continue;
    let text = line.text;
    const hasSchedule = RESULT_DATE.test(text) || RESULT_APPROXIMATE.test(text) || /예정|추후|별도\s*공지|이내/.test(text) || /개별\s*(?:통보|안내|연락)|(?:통보|안내|연락).*개별/.test(text);
    const next = all[i + 1];
    if (!hasSchedule && next && next.chunk_id === line.chunk_id && (RESULT_DATE.test(next.text) || RESULT_APPROXIMATE.test(next.text) || /개별\s*(?:통보|안내|연락)|(?:통보|안내|연락).*개별/.test(next.text))) text = `${text} ${next.text}`;
    candidates.push({ ...line, text });
  }
  const normalized = (text: string) => text.replace(/\s+/g, " ").trim();
  const specificSelection = candidates.some((x) => /선정|선발|합격/.test(x.text));
  const relevantCandidates = specificSelection ? candidates.filter((x) => /선정|선발|합격/.test(x.text)) : candidates;
  const evidence = unique(relevantCandidates, 8).filter((x, i, list) =>
    list.findIndex((y) => normalized(y.text) === normalized(x.text)) === i
      && !list.some((y, j) => j !== i && y.chunk_id === x.chunk_id && normalized(y.text).length > normalized(x.text).length && normalized(y.text).includes(normalized(x.text))),
  );
  if (!evidence.length) {
    const absent = field([], attachments);
    return absent;
  }
  const varied = evidence.length > 1;
  const collision = evidence.some((x) => /접수\s*마감|신청\s*마감|접수기간|신청기간|서류\s*평가|서면\s*평가|면접|협약|사업\s*수행/.test(x.text));
  if (varied || staged || collision) return { status: "needs_confirmation", evidence };
  const text = evidence[0].text;
  const kind: SelectionResultKind = /예정|추후|별도\s*공지|이내|변경\s*가능/.test(text) || RESULT_APPROXIMATE.test(text) ? "expected"
    : RESULT_DATE.test(text) ? "date"
      : "method_only";
  return { status: "found", kind, evidence };
}

function relevant(items: SummaryEvidence[], pattern: RegExp, limit: number, requireContext?: RegExp): SummaryEvidence[] {
  return unique(items.filter((item) => pattern.test(item.text) && (!requireContext || requireContext.test(item.text))), limit);
}

export function noticeSummary(sections: SummaryEvidence[], attachments: SummaryAttachments = null, title?: string, metadata: SummaryPeriodMetadata = null): NoticeSummary {
  const attach = attachmentState(attachments);
  const purposeLines = lines(sections, PURPOSE_KEYS);
  const benefitLines = lines(sections, BENEFIT_KEYS);
  const eligibilityLines = lines(sections, ELIGIBILITY_KEYS);
  const periodLines = lines(sections, PERIOD_KEYS);
  const methodLines = lines(sections, METHOD_KEYS);
  const prepLines = lines(sections, PREPARATION_KEYS);
  const normalize = (text: string) => text.toLocaleLowerCase().replace(/[\s\p{P}\p{S}]+/gu, "");
  const normalizedTitle = title ? normalize(title) : "";
  const purpose = ranked(purposeLines.filter((x) => !normalizedTitle || normalize(x.text) !== normalizedTitle), [/목적|목표/, /사업|개요|프로그램/, /지원|대상/], 2);
  const support = ranked(benefitLines, [/지원\s*내용|지원\s*항목|지원\s*분야/, /융자|대출|보증|멘토링|컨설팅|교육|공간|입주|실증|바우처|사업화/, /지원|제공|혜택/], 2)
    .map((x) => /현물|멘토링|컨설팅|교육|공간|입주|실증|바우처|장비\s*이용|서비스/.test(x.text) ? { ...x, supportKind: "non_cash" as const } : x);
  const amount = amountEvidence(benefitLines);
  const selfPayLines = relevant([...benefitLines, ...periodLines], /자부담|자기\s*부담|본인\s*부담|매칭|지원율|지원\s*비율|보조율|(?:지원|보조).*\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*%.*(?:지원|보조)/i, 5);
  // 조건을 요약·결합하지 않고 구역별 원문 구절을 그대로 연결해 AND/OR/제외 표현을 보존한다.
  const eligibility = unique([
    ...lines(sections, new Set(["eligibility_api", "att_eligibility"])),
    ...lines(sections, new Set(["att_exclusion", "exclusion_api"])),
  ].filter((x) => /대상|자격|신청|기업|창업|제외|불가|아닌|않|금지|제한|부적격|또는|모두|각\s*호|다음\s*중/.test(x.text)), 5);
  const structuredDates = [metadata?.application_start, metadata?.application_end ?? metadata?.deadline].filter((x): x is string => !!x);
  const extractedPeriods = periodEvidence(periodLines);
  const periodDates = (text: string) => [...text.matchAll(/(?:(20\d{2})[.\-/년]\s*)?(\d{1,2})[.\-/월](?:\s*(\d{1,2})\s*일?)?/g)]
    .map((m) => ({ year: m[1] ?? null, month: m[2].padStart(2, "0"), day: m[3]?.padStart(2, "0") ?? null }));
  const periodKeys = new Set(extractedPeriods.map((e) => periodDates(e.text).map((x) => `${x.year ?? ""}-${x.month}-${x.day}`).join("/"))
    .filter((x) => x && x !== "/"));
  const ambiguousPeriod = periodKeys.size > 1;
  const conflictingPeriod = structuredDates.length > 0 && extractedPeriods.length > 0 && structuredDates.some((date) =>
    !extractedPeriods.some((e) => periodDates(e.text).some((part) => date.slice(5, 7) === part.month && (!part.day || date.slice(8, 10) === part.day) && (!part.year || date.slice(0, 4) === part.year))));
  const period = structuredDates.length > 0 && !conflictingPeriod && !ambiguousPeriod ? [] : extractedPeriods;
  const method = unique(methodLines.filter((x) => /신청|접수|온라인|방문|제출|포털|홈페이지|이메일|우편/.test(x.text)), 2);
  const preparation = unique(prepLines.filter((x) => /제출|서류|첨부|준비|발급|신청서|사업계획서|증명서/.test(x.text)), 3);
  const benefitText = sections.filter((x) => BENEFIT_KEYS.has(base(x.section))).map((x) => x.text).join("\n");
  const methodText = sections.filter((x) => METHOD_KEYS.has(base(x.section))).map((x) => x.text).join("\n");
  const allText = sections.map((x) => x.text).join("\n");
  return {
    purpose: field(purpose, attach),
    support: field(support, attach),
    amountField: amount.some((x) => x.amountKind === "unclassified")
      ? { status: "needs_confirmation", evidence: amount }
      : field(amount, attach),
    selfPayField: field(selfPayLines, attach),
    eligibility: field(eligibility, attach),
    period: structuredDates.length > 0 && !conflictingPeriod && !ambiguousPeriod
      ? { status: "structured", evidence: [] }
      : conflictingPeriod || ambiguousPeriod
        ? { status: "needs_confirmation", evidence: period }
        : field(period, attach),
    selectionResult: selectionResultField(sections, attach),
    applicationMethod: field(method, attach),
    preparation: field(preparation, attach),
    attachmentNote: attach.note,
    benefitLine: firstLine(benefitText, 90, BENEFIT_HEADING),
    method: firstLine(methodText, 90, METHOD_HEADING),
    selfPay: selfPay(benefitText) ?? selfPay(allText),
  };
}
