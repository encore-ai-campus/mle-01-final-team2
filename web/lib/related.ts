// 공고 상세 '관련 공고' 표 보조(2026-12-15 화면 문구 정리)
/** 관련 공고에서 제목(공백 무시)·지역·마감이 같은 줄은 화면에서 하나만(같은 공고가 기업마당·K-Startup에 따로 올라온 경우) */
export function dedupeRelated<T extends { title?: string | null; region?: string | null; region_label?: string | null; deadline?: string | null }>(list: T[]): T[] {
  const seen = new Set<string>();
  return list.filter((r) => {
    const k = [(r.title ?? "").replace(/\s+/g, ""), r.region_label ?? r.region ?? "", r.deadline ?? ""].join("|");
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}
