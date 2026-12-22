// 필수 서류 보관함과 공고의 제출 서류를 잇는 공통 코드(2026-12-03 사용자 결정, 팀 검토 전).
// - 서류 종류 목록: 지원사업 공고에 자주 나오는 서류만. 공고마다 양식이 다른 신청서·동의서는 넣지 않는다.
// - 공고 글에서 서류 찾기: 모델 없이 규칙으로. '사업자등록증상 소재지'처럼 자격 조건에 나온 낱말은 제출 서류가 아니므로,
//   신청 방법 구역이거나 같은 줄에 제출·서류·첨부 같은 말이 있을 때만 센다. 못 찾으면 '원문 확인'으로 둔다(지어내지 않는다).
// - 보관함 파일 경로: '<사용자 ID>/<올린 시각>.<종류>-<원래 이름 base64url>'. 예전 경로('<시각>-<이름>')도 읽는다.
import { supabase } from "@/lib/auth";

export const BUCKET = "user-documents";

// caution: 올리기 전에 보이는 안내(주민등록번호 뒷자리 가리기 등). 이 종류를 목록에서 뺄지는 팀 결정(회의 결정표 A-1)
export type DocType = { id: string; label: string; re: RegExp; file?: RegExp; caution?: string };

const MASK_RRN = "주민등록번호 뒷자리(7자리)는 가리고 올리세요. 제출할 때 원본이 필요하면 그때 새로 발급받으세요.";

export const DOC_TYPES: DocType[] = [
  { id: "biz_reg", label: "사업자등록증", re: /사업자\s*등록\s*증/, file: /사업자\s*등록|사업자등록증/ },
  { id: "corp_reg", label: "법인 등기사항증명서", re: /법인\s*등기|등기사항\s*전부\s*증명|등기부\s*등본/, file: /등기/ },
  { id: "national_tax", label: "국세 납세증명서", re: /국세[^\n]{0,8}(?:완납|납세)|납세\s*증명/, file: /국세|납세/ },
  { id: "local_tax", label: "지방세 납세증명서", re: /지방세[^\n]{0,8}(?:완납|납세)/, file: /지방세/ },
  { id: "financial", label: "재무제표", re: /재무\s*제표|재무상태표|손익계산서/, file: /재무|손익/ },
  { id: "vat", label: "부가세 과세표준증명", re: /부가가치세[^\n]{0,6}과세\s*표준|과세\s*표준\s*증명/, file: /과세\s*표준|부가세/ },
  { id: "sme_cert", label: "중소기업확인서", re: /중소기업\s*확인서/, file: /중소기업\s*확인/ },
  { id: "venture_cert", label: "벤처기업확인서", re: /벤처기업\s*확인서/, file: /벤처/ },
  { id: "startup_cert", label: "창업기업확인서", re: /창업기업\s*확인서/, file: /창업기업/ },
  { id: "women_cert", label: "여성기업확인서", re: /여성기업\s*확인서/, file: /여성기업/ },
  { id: "insurance", label: "4대보험 가입자 명부", re: /(?:4대|사대)\s*보험[^\n]{0,10}(?:명부|가입)|가입자\s*명부/, file: /4대|사대|가입자\s*명부/ },
  { id: "resident", label: "주민등록등·초본", re: /주민등록\s*(?:등|초)본/, file: /주민등록/, caution: MASK_RRN },
  { id: "id_card", label: "신분증 사본", re: /신분증/, file: /신분증/, caution: MASK_RRN },
  { id: "biz_plan", label: "사업계획서", re: /사업\s*계획서/, file: /사업\s*계획/ },
];
export const DOC_LABEL: Record<string, string> = Object.fromEntries(DOC_TYPES.map((d) => [d.id, d.label]));
export const DOC_CAUTION: Record<string, string> = Object.fromEntries(DOC_TYPES.filter((d) => d.caution).map((d) => [d.id, d.caution!]));

const SUBMIT_SECTIONS = new Set(["apply_method", "att_method", "att_documents", "att_apply"]);
const SUBMIT_WORDS = /제출|서류|구비|첨부|사본|증빙|발급|원본|준비물/;
// 신청 때가 아닌 서류(결과 보고·정산)와 '확인서 발급이 가능한 기업' 같은 자격 문장은 뺀다
const NOT_SUBMIT = /결과\s*보고|정산|발급(?:이|받을\s*수)?\s*가능/;
const base = (k: string) => k.split("@")[0].replace(/_\d+$/, "");

/** 공고 원문 구역에서 제출 서류로 보이는 종류 id(목록 순서). */
export function requiredDocs(sections: { section: string; text: string }[]): string[] {
  const found = new Set<string>();
  for (const s of sections) {
    const always = SUBMIT_SECTIONS.has(base(s.section));
    for (const line of s.text.split(/\n+/)) {
      if (NOT_SUBMIT.test(line) || (!always && !SUBMIT_WORDS.test(line))) continue;
      for (const d of DOC_TYPES) if (d.re.test(line)) found.add(d.id);
    }
  }
  return DOC_TYPES.filter((d) => found.has(d.id)).map((d) => d.id);
}

/** 제출 서류를 적어 두는 구역(신청 방법·첨부 제출 서류 등) 중 첫 구역의 ID. 없으면 null.
 *  규칙으로 서류를 못 찾았을 때 '원문에서 직접 확인' 버튼이 이 구역으로 보낸다. */
export function submitSectionId(sections: { chunk_id: string; section: string }[]): string | null {
  return sections.find((s) => SUBMIT_SECTIONS.has(base(s.section)))?.chunk_id ?? null;
}

// 발급일이 중요한 서류(공고가 '최근 ○개월 이내 발급분'을 요구하는 일이 잦다). 발급일은 모르므로 올린 날로 어림한다
export const DATED_DOCS = new Set(["national_tax", "local_tax", "corp_reg", "vat", "insurance", "resident"]);
export const STALE_DAYS = 30;

/** 종류별로 가장 최근에 올린 날. 종류를 정하지 않은 파일은 뺀다. */
export function latestByType(docs: Pick<StoredDoc, "type" | "at">[]): Map<string, string | null> {
  const m = new Map<string, string | null>();
  for (const d of docs) {
    if (!d.type) continue;
    const prev = m.get(d.type);
    if (!m.has(d.type) || (d.at && (!prev || d.at > prev))) m.set(d.type, d.at);
  }
  return m;
}

/** 발급일이 중요한 서류를 올린 지 며칠 지났는지. STALE_DAYS를 넘지 않았거나 날짜를 모르면 null. */
export function staleDays(type: string, at: string | null, now: Date = new Date()): number | null {
  if (!DATED_DOCS.has(type) || !at) return null;
  const t = Date.parse(at);
  if (Number.isNaN(t)) return null;
  const days = Math.floor((now.getTime() - t) / 86_400_000);
  return days > STALE_DAYS ? days : null;
}

/** 파일 이름으로 서류 종류 짐작. 모르면 "" (기타). */
export function guessDocType(fileName: string): string {
  const n = fileName.normalize("NFC");
  return DOC_TYPES.find((d) => d.file?.test(n))?.id ?? "";
}

export function b64url(s: string): string {
  let bin = "";
  new TextEncoder().encode(s).forEach((b) => (bin += String.fromCharCode(b)));
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function unb64url(s: string): string {
  try {
    const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
    return new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)));
  } catch {
    return s;
  }
}

/** 보관함 파일 이름(경로 마지막 조각)을 만든다. */
export function docKey(name: string, type: string): string {
  return `${Date.now()}${type ? `.${type}` : ""}-${b64url(name)}`;
}

/** '<시각>[.<종류>]-<이름 base64url>' 을 원래 이름과 종류로 되살린다. */
export function parseDocKey(key: string): { name: string; type: string } {
  const m = key.match(/^(\d+)(?:\.([a-z_]+))?-(.+)$/);
  return m ? { name: unb64url(m[3]), type: m[2] ?? "" } : { name: key, type: "" };
}

export type StoredDoc = { path: string; name: string; type: string; size: number | null; at: string | null };

/** 내 보관함 목록. 로그인하지 않았거나 Supabase가 꺼져 있으면 null. */
export async function listDocs(uid: string): Promise<StoredDoc[] | null> {
  const sb = await supabase();
  if (!sb) return null;
  const { data, error } = await sb.storage.from(BUCKET).list(uid, { limit: 100, sortBy: { column: "created_at", order: "desc" } });
  if (error) return null;
  return data
    .filter((f) => f.id)
    .map((f) => ({ path: `${uid}/${f.name}`, ...parseDocKey(f.name), size: (f.metadata?.size as number | undefined) ?? null, at: f.created_at }));
}
