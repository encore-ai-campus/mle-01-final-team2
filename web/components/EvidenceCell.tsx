// 판정 근거 칸(조건별 검증 표·챗봇 판정 카드·판정 화면 공통, 2026-12-17).
// 공고 등록 정보(필드=값)는 화면 이름으로 바꾸고 '공고 등록 정보' 꼬리표를, 원문 문장은 '공고 원문' 꼬리표를 단다.
import { EVIDENCE_SOURCE, evidenceView } from "@/lib/evidence";
import { unescapeMd } from "@/lib/labels";

export default function EvidenceCell({ text, empty = "—" }: { text: string | null | undefined; empty?: string }) {
  const v = evidenceView(text);
  if (v.kind === "NONE") return <>{empty}</>;
  return (
    <>
      <span title={v.kind === "FIELD" ? `등록 정보 원래 값: ${v.raw}` : undefined}>{unescapeMd(v.label)}</span>{" "}
      <span className={`ev-src ${v.kind}`}>{EVIDENCE_SOURCE[v.kind]}</span>
    </>
  );
}
