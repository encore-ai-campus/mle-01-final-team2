"use client";
// 오류 제보 목록(EX-03 "오류 제보"에서 온 것). 관리자만 쓴다. 최근 순.
// 저장은 임시(R-1, 사용자 결정 2026-11-29, 팀 검토 전): 서버 로컬 파일. 처리 상태 바꾸기는 처리 담당·흐름을 팀이 정한 뒤 붙인다.
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { errorMessage } from "@/lib/labels";
import { apiFetch } from "@/lib/auth";

type Item = {
  report_id: string;
  created_at: string;
  status: string;
  notice_id: string;
  notice_title: string | null;
  user_id: string;
  kind: string;
  message: string;
  evaluation_id: string | null;
  reason_codes: string[];
};
type ListRes = { total: number; counts: Record<string, number>; kinds: Record<string, string>; items: Item[] };

const STATUS: Record<string, string> = { NEW: "새 제보" };
const PAGE = 50;

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short" });
}

export default function ReportListPage() {
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<ListRes | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    const p = new URLSearchParams({ offset: String(offset), limit: String(PAGE) });
    if (kind) p.set("kind", kind);
    if (q.trim()) p.set("notice_id", q.trim());
    setError("");
    apiFetch(`/api/admin/reports?${p}`)
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (!r.ok) throw new Error(errorMessage(d, r.status));
        setData(d);
      })
      .catch((e: Error) => {
        setData(null);
        setError(e.message);
      });
  }, [kind, q, offset]);

  useEffect(() => load(), [load]);

  const counts = data?.counts ?? {};
  const kinds = data?.kinds ?? {};
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <main>
      <h1>운영 · 오류 제보</h1>
      <div className="muted">
        사용자가 공고 화면에서 보낸 조건 해석·원문·판정 오류입니다. 저장은 임시(서버 로컬 파일)이며 받을 곳은 팀이 정한 뒤 바뀝니다.{" "}
        <Link href="/admin">시스템 상태로</Link> · <Link href="/admin/reviews">요건 검수 큐로</Link>
      </div>
      <section className="panel">
        <div className="row" style={{ marginTop: 0 }}>
          <button type="button" className={kind === "" ? "primary" : ""} onClick={() => (setKind(""), setOffset(0))}>
            전체 {all.toLocaleString()}
          </button>
          {Object.entries(kinds).map(([k, label]) => (
            <button key={k} type="button" className={kind === k ? "primary" : ""} onClick={() => (setKind(k), setOffset(0))}>
              {label} {(counts[k] ?? 0).toLocaleString()}
            </button>
          ))}
        </div>
        <div className="row">
          <input placeholder="공고 ID 검색" value={q} onChange={(e) => (setQ(e.target.value), setOffset(0))} aria-label="공고 ID 검색" />
          <span style={{ flex: 1 }} />
          <button type="button" onClick={load}>
            다시 불러오기
          </button>
        </div>
        {error && (
          <div className="banner">
            {error} <Link href="/login">로그인</Link>
          </div>
        )}
        {data && data.total === 0 && <div className="muted" style={{ marginTop: 8 }}>받은 제보가 없습니다.</div>}
        {data && data.total > 0 && (
          <>
            <div className="muted" style={{ marginTop: 8 }}>
              {data.total.toLocaleString()}건 중 {offset + 1}–{Math.min(offset + PAGE, data.total)}
            </div>
            <div className="table-wrap">
              <table className="review-list">
                <thead>
                  <tr>
                    <th>접수</th>
                    <th>공고</th>
                    <th>종류</th>
                    <th>내용</th>
                    <th>상태</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((it) => (
                    <tr key={it.report_id}>
                      <td>
                        {when(it.created_at)}
                        <div className="muted">{it.report_id}</div>
                      </td>
                      <td>
                        <Link href={`/notices/${encodeURIComponent(it.notice_id)}?tab=source`}>{it.notice_title || it.notice_id}</Link>
                        <div className="muted">
                          {it.notice_id} · <Link href={`/admin/reviews/${encodeURIComponent(it.notice_id)}`}>검수 큐에서 열기</Link>
                        </div>
                      </td>
                      <td>{kinds[it.kind] ?? it.kind}</td>
                      <td style={{ whiteSpace: "pre-wrap" }}>
                        {it.message || <span className="muted">(내용 없음)</span>}
                        {it.reason_codes.length > 0 && <div className="muted">사유 코드 {it.reason_codes.join(", ")}</div>}
                      </td>
                      <td>
                        <span className="badge NEEDS_CHECK">{STATUS[it.status] ?? it.status}</span>
                        <div className="muted">{it.user_id}</div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="row">
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                이전
              </button>
              <button type="button" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>
                다음
              </button>
            </div>
          </>
        )}
      </section>
    </main>
  );
}
