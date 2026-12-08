// SCR-04 신청서 초안. 공고 첨부 양식(N-04)이나 사용자가 넣은 양식(D-04)으로 초안을 만든다(FR-N20, 2026-12-08).
import ApplyDraft from "@/components/ApplyDraft";

export default async function ApplyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ApplyDraft id={decodeURIComponent(id)} />;
}
