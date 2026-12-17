// 판정 근거 한 줄을 화면 말로 바꾼다(2026-12-17 근거 표시 점검).
// 엔진(tools/graphrag/cleaned.py·data.py)은 공고 등록 정보(K-Startup 구조화 필드·주관 기관)에서 온 조건의 근거를
// `필드=값`(예: supt_regin=전국, biz_enyy=1년미만,3년미만)으로 남긴다. 점검 도구가 이 형식을 읽으므로 엔진은 그대로 두고 화면에서만 바꾼다.
// - FIELD: 공고 등록 정보 값. 원문 문장이 아니라 형광펜을 칠하지 않는다
// - QUOTE: 공고 원문 문장. 원문 탭에서 형광펜으로 칠한다
// - NONE: 근거 없음

export type EvidenceKind = "FIELD" | "QUOTE" | "NONE";
export type EvidenceView = { kind: EvidenceKind; label: string; raw: string };

/** 구조화 필드 → 화면 이름 */
export const EVIDENCE_FIELD: Record<string, string> = {
  supt_regin: "지원 지역",
  jurisdiction_org_sido: "주관 기관 소재지(지역으로 봄)",
  biz_enyy: "업력",
  biz_trgt_age: "대표자 나이",
  aply_trgt: "신청 대상",
};

/** 형광펜으로 칠할 만한 최소 글자 수(이보다 짧은 문구는 너무 흔하다) */
export const MIN_QUOTE = 4;

const FIELD_RE = /^([A-Za-z][A-Za-z0-9_]*)=([\s\S]*)$/;

/** 쉼표로 이은 선택지 값을 읽기 쉽게: "1년미만,3년미만" → "1년미만, 3년미만" */
function listText(v: string): string {
  return v
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean)
    .join(", ");
}

export function evidenceView(text: string | null | undefined): EvidenceView {
  const raw = (text ?? "").trim();
  if (!raw) return { kind: "NONE", label: "", raw };
  const m = FIELD_RE.exec(raw);
  if (m) {
    const name = EVIDENCE_FIELD[m[1]] ?? "공고 등록 정보";
    const value = listText(m[2]) || "값 없음";
    return { kind: "FIELD", label: `${name}: ${value}`, raw };
  }
  return { kind: "QUOTE", label: raw, raw };
}

/** 원문 탭 형광펜에 쓸 근거 문구: 원문 문장(QUOTE)이고 충분히 긴 것만 */
export function highlightPhrases(texts: (string | null | undefined)[]): string[] {
  const out = new Set<string>();
  for (const t of texts) {
    const v = evidenceView(t);
    if (v.kind === "QUOTE" && v.raw.length >= MIN_QUOTE) out.add(v.raw);
  }
  return [...out];
}

/** 근거 출처 표시 글자 */
export const EVIDENCE_SOURCE: Record<EvidenceKind, string> = {
  FIELD: "공고 등록 정보",
  QUOTE: "공고 원문",
  NONE: "",
};
