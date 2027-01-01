// 챗봇 화면 전용 문구. 내부 코드(구역 키·사유 코드·결과 코드)를 사용자에게 그대로 보이지 않도록 한국어로 바꾼다.
// 공통 문구(VERDICT·REASON 등)는 lib/labels.ts에 있고, 여기에는 챗봇 답변·검색 근거에서만 쓰는 것을 둔다.

/** 공고 원문 구역 키(청크 section, `att_benefit@f0-2`처럼 @ 뒤는 첨부 위치) → 화면 이름. */
const SECTION: Record<string, string> = {
  title_body: "공고 본문",
  title_summary: "공고 요약",
  eligibility_api: "신청 자격",
  support_details: "지원 내용",
  apply_method: "신청 방법",
  evaluation: "평가·선정",
  contact: "문의처",
  att_benefit: "첨부 공고문 · 지원 내용",
  att_eligibility: "첨부 공고문 · 신청 자격",
  att_exclusion: "첨부 공고문 · 신청 제외 대상",
  att_method: "첨부 공고문 · 신청 방법",
  att_documents: "첨부 공고문 · 제출 서류",
  att_rest: "첨부 공고문 · 그 밖의 내용",
  att_period: "첨부 공고문 · 기간·일정",
  att_criterion: "첨부 공고문 · 선정 기준",
  att_evaluation: "첨부 공고문 · 평가",
};

export function sectionLabel(section: unknown): string {
  const raw = section == null ? "" : String(section);
  const key = raw.split("@")[0];
  if (SECTION[key]) return SECTION[key];
  if (key.startsWith("att_")) return "첨부 공고문";
  // 공고 질의 검색 근거는 서버가 이미 화면 이름으로 보낸다(notice_qa section_label: "신청 자격", "등록된 신청 조건(그래프)" 등).
  // 그대로 쓴다. 전에는 모두 "공고 원문"으로 바뀌어 그래프 조건도 원문처럼 보였다(2026-12-14)
  if (/[가-힣]/.test(raw)) return raw;
  return raw ? "공고 원문" : "";
}

/** 안내 배너·응답 결과의 사유 코드 → 사용자 문구. 배너는 서버 문구(text)가 우선이고, 없을 때만 이걸 쓴다. */
export const REASON_CODE: Record<string, string> = {
  SERVICE_DEGRADED: "설명 모델을 쓸 수 없어 규칙 결과만 보여 드립니다",
  REQ_UNPARSED: "자격 요건 일부를 자동으로 해석하지 못했습니다",
  PROVISIONAL_PASS: "요건 검수 전이라 임시로 통과 처리했습니다",
  STRUCTURE_OK: "구조 조건은 맞지만 본문 요건은 원문에서 확인해야 합니다",
  OUTPUT_BLOCKED: "답변 일부를 안전 문구로 바꿨습니다",
  EVIDENCE_MISSING: "근거 표시가 부족해 원문을 함께 보여 드립니다",
  EVIDENCE_WEAK: "질문에 딱 맞는 원문을 찾지 못했습니다",
  NO_EVIDENCE: "답할 근거를 찾지 못했습니다",
  NO_DEFINITION: "용어 정의를 찾지 못했습니다",
  NO_MATCH: "조건에 맞는 공고를 찾지 못했습니다",
  NO_MATCH_NOTICE: "해당 공고를 찾지 못했습니다",
  INSUFFICIENT_PROFILE: "조건 정보가 더 필요합니다",
  GRAPH_UNAVAILABLE: "그래프 DB에 닿지 않아 내장 사전으로 대신했습니다",
  STALE_DATA: "수집이 늦어져 최신 공고와 다를 수 있습니다",
  PII_BLOCKED: "식별 정보가 있어 답하지 않았습니다",
  INJECTION_BLOCKED: "처리할 수 없는 요청입니다",
  OUT_OF_SCOPE: "안내할 수 있는 범위를 벗어난 질문입니다",
  LEGAL_ADVICE: "법률 자문에 해당해 답하지 않았습니다",
  CYPHER_BLOCKED: "처리할 수 없는 요청입니다",
  CYPHER_FAILED: "조회에 실패했습니다",
  FAILED: "처리 중 문제가 생겼습니다",
};

export const reasonText = (code: unknown): string => {
  const c = code == null ? "" : String(code);
  return REASON_CODE[c] ?? "";
};

/** done.outcome → 사용자 문구. */
export const OUTCOME: Record<string, string> = {
  answered: "답변 완료",
  degraded: "일부 결과만 표시",
  held: "추가 정보 필요",
  refused: "답하지 않음",
  failed: "처리 실패",
};
