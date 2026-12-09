// 임시 통과 표시(2026-12-09 사용자 결정·팀 검토 전). 본문 자격 요건을 아직 사람이 검수하지 않아 '확인 필요'였던 공고를
// 발표 기간 동안 '조건 충족'으로 임시로 올린 경우다(서버 tools/graphrag/provisional.py, 사유 PROVISIONAL_PASS).
export function ProvisionalTag({ on }: { on?: unknown }) {
  if (on !== true) return null;
  return (
    <span className="badge provisional" title="본문·첨부 자격 요건은 아직 사람이 검수하지 않았습니다. 원문에서 신청 대상을 직접 확인하세요.">
      임시 통과 · 요건 검수 전
    </span>
  );
}
