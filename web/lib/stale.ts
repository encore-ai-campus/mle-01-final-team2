// 수집 지연 안내(2026-12-15 화면 정리). 예전에는 결과를 가리는 큰 상태 화면(STALE_DATA)이었다. 결과는 그대로 쓸 수 있으니 한 줄로 알린다
// meta.data_as_of: 출처별 마지막 수집 시각(ISO). 가장 오래된 값을 기준으로 며칠 늦었는지 말한다
export function staleText(asOf: Record<string, string> | null | undefined, now: Date = new Date()): string {
  const times = Object.values(asOf ?? {})
    .map((v) => new Date(v))
    .filter((d) => !Number.isNaN(d.getTime()));
  if (!times.length) return "공고 수집이 늦어져 최신 공고가 빠졌을 수 있습니다. 마감일과 변경 사항은 공고 원문에서 확인하세요.";
  const oldest = new Date(Math.min(...times.map((d) => d.getTime())));
  const days = Math.floor((now.getTime() - oldest.getTime()) / 86_400_000);
  // 한국 시간 기준 날짜(서버·CI가 UTC여도 같은 날짜가 나오게)
  const kst = new Date(oldest.getTime() + 9 * 3_600_000);
  const when = `${kst.getUTCMonth() + 1}/${kst.getUTCDate()}`;
  const late = days >= 1 ? `${days}일 전(${when})` : `${when}`;
  return `마지막 공고 수집이 ${late}이라 최신 공고가 빠졌을 수 있습니다. 마감일과 변경 사항은 공고 원문에서 확인하세요.`;
}
