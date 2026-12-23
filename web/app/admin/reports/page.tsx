"use client";
// 오류 제보 목록(EX-03 "오류 제보"에서 온 것). 관리자만 쓴다. 최근 순.
// 저장은 임시(R-1, 사용자 결정 2026-11-29, 팀 검토 전): 서버 로컬 파일. 처리 상태 4개(새 제보·확인 중·반영함·해당 없음)도 임시값이다.
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { caughtMessage, errorMessage } from "@/lib/labels";
import { apiFetch } from "@/lib/auth";
import AdminNav from "@/components/AdminNav";

type Item = {
  report_id: string;
  created_at: string;
  status: string;
  notice_id: string;
  notice_title: string | null;
  user_id: string | null;
  kind: string;
  message: string;
  evaluation_id: string | null;
  reason_codes?: string[] | null; // 예전 제보에는 없을 수 있다
  admin_note?: string;
  handled_by?: string;
  handled_at?: string;
};
type ListRes = {
  total: number;
  counts: Record<string, number>;
  status_counts: Record<string, number>;
  kinds: Record<string, string>;
  statuses: Record<string, string>;
  items: Item[];
};

const STATUS_CLASS: Record<string, string> = { NEW: "NEEDS_CHECK", IN_REVIEW: "NEEDS_CHECK", RESOLVED: "ELIGIBLE", DISMISSED: "" };
const PAGE = 50;

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short" });
}

// 한 줄의 처리 상태 칸: 지금 상태 배지 + 메모 + 다른 상태로 바꾸는 버튼
function StatusCell({ it, statuses, onSaved }: { it: Item; statuses: Record<string, string>; onSaved: (r: Item) => void }) {
  const [note, setNote] = useState(it.admin_note ?? "");
  const [saving, setSaving] = useState("");
  const [err, setErr] = useState("");

  async function save(status: string) {
    setSaving(status);
    setErr("");
    try {
      const r = await apiFetch(`/api/admin/reports/${encodeURIComponent(it.report_id)}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ status, note }),
      });
      const d = await r.json().catch(() => null);
      if (!r.ok) throw new Error(errorMessage(d, r.status));
      onSaved(d.report as Item);
    } catch (e) {
      setErr(caughtMessage(e, true));
    } finally {
      setSaving("");
    }
  }

  return (
    <div className="report-status">
      <span className={`badge ${STATUS_CLASS[it.status] ?? ""}`}>{statuses[it.status] ?? it.status}</span>
      {it.handled_by && (
        <div className="muted">
          {it.handled_by} · {it.handled_at ? when(it.handled_at) : ""}
        </div>
      )}
      <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} placeholder="처리 메모(선택)" aria-label="처리 메모" />
      <div className="report-status-buttons">
        {Object.entries(statuses)
          .filter(([k]) => k !== it.status)
          .map(([k, label]) => (
            <button key={k} type="button" disabled={!!saving} onClick={() => void save(k)}>
              {saving === k ? "저장 중…" : k === "NEW" ? "새 제보로" : label}
            </button>
          ))}
      </div>
      {err && <div className="banner">{err}</div>}
    </div>
  );
}

export default function ReportListPage() {
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<ListRes | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    const p = new URLSearchParams({ offset: String(offset), limit: String(PAGE) });
    if (kind) p.set("kind", kind);
    if (status) p.set("status", status);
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
        setError(caughtMessage(e));
      });
  }, [kind, status, q, offset]);

  useEffect(() => load(), [load]);

  const counts = data?.counts ?? {};
  const kinds = data?.kinds ?? {};
  const statuses = data?.statuses ?? {};
  const statusCounts = data?.status_counts ?? {};
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <main>
      <h1>운영 · 오류 제보</h1>
      <AdminNav />
      <div className="muted">
        사용자가 공고 화면에서 보낸 오류와, 챗봇이 답을 유보하거나 복구하지 못해 자동으로 넘긴 공고입니다. 저장은 임시(서버 로컬 파일)이며 받을 곳은 팀이 정한 뒤 바뀝니다.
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
          <span className="muted">상태</span>
          <button type="button" className={status === "" ? "primary" : ""} onClick={() => (setStatus(""), setOffset(0))}>
            전체
          </button>
          {Object.entries(statuses).map(([k, label]) => (
            <button key={k} type="button" className={status === k ? "primary" : ""} onClick={() => (setStatus(k), setOffset(0))}>
              {label} {(statusCounts[k] ?? 0).toLocaleString()}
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
            {error}{" "}
            <button type="button" className="link" onClick={load}>
              다시 시도
            </button>{" "}
            <Link href="/login">로그인</Link>
          </div>
        )}
        {data && data.total === 0 && <div className="muted" style={{ marginTop: 8 }}>받은 제보가 없습니다.</div>}
        {data && data.total > 0 && (
          <>
            <div className="muted" style={{ marginTop: 8 }}>
              {data.total.toLocaleString()}건 중 {offset + 1}–{Math.min(offset + PAGE, data.total)}
            </div>
            <div className="table-wrap">
              <table className="review-list report-list">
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
                        {it.notice_id ? (
                          <>
                            <Link href={`/notices/${encodeURIComponent(it.notice_id)}?tab=source`}>{it.notice_title || it.notice_id}</Link>
                            <div className="muted">
                              {it.notice_id} · <Link href={`/admin/reviews/${encodeURIComponent(it.notice_id)}`}>검수 큐에서 열기</Link>
                            </div>
                          </>
                        ) : (
                          <span className="muted">(공고를 지목하지 않은 질문)</span>
                        )}
                      </td>
                      <td>{kinds[it.kind] ?? it.kind}</td>
                      <td style={{ whiteSpace: "pre-wrap" }}>
                        {it.message || <span className="muted">(내용 없음)</span>}
                        {!!it.reason_codes?.length && <div className="muted">사유 코드 {it.reason_codes.join(", ")}</div>}
                      </td>
                      <td>
                        <StatusCell
                          key={`${it.report_id}:${it.status}`}
                          it={it}
                          statuses={statuses}
                          onSaved={() => load()}
                        />
                        {it.user_id && <div className="muted">보낸 사람 {it.user_id}</div>}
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
