"use client";
// 공고 변경 목록(M-05, FR-N11). 내용이 바뀐 공고와 이전 판이 남아 있는지를 보인다. 검수자와 관리자가 쓴다.
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import AdminNav from "@/components/AdminNav";
import ErrorBanner from "@/components/ErrorBanner";
import Pager from "@/components/Pager";
import { apiFetch } from "@/lib/auth";
import { caughtMessage, errorMessage, SOURCE } from "@/lib/labels";

import "../ops.css";

type Item = {
  notice_id: string;
  title: string | null;
  source_system: string | null;
  state: string;
  detected_at: string | null;
  versions: number;
  changed: string[];
  is_open: boolean;
};
type ListRes = { total: number; counts: Record<string, number>; states: Record<string, string>; items: Item[]; partial: boolean };

const PAGE = 20;
const STATE_CLASS: Record<string, string> = { STORED: "ELIGIBLE", REVIEW_ONLY: "NEEDS_CHECK", NONE: "" };

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Seoul" });
}

export default function ChangeListPage() {
  const [state, setState] = useState("");
  const [openOnly, setOpenOnly] = useState(false);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ListRes | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    const p = new URLSearchParams({ offset: String((page - 1) * PAGE), limit: String(PAGE) });
    if (state) p.set("state", state);
    if (openOnly) p.set("open_only", "true");
    if (q.trim()) p.set("q", q.trim());
    let stale = false;
    setBusy(true);
    setError("");
    apiFetch(`/api/admin/changes?${p}`)
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (!r.ok) throw new Error(errorMessage(d, r.status));
        if (!stale) setData(d);
      })
      .catch((e: Error) => {
        if (stale) return;
        setData(null);
        setError(caughtMessage(e));
      })
      .finally(() => {
        if (!stale) setBusy(false);
      });
    return () => {
      stale = true;
    };
  }, [state, openOnly, q, page]);

  useEffect(() => load(), [load]);

  const counts = data?.counts ?? {};
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <main>
      <h1>운영 · 공고 변경</h1>
      <AdminNav />
      <div className="muted">
        내용이 바뀐 공고입니다. 이전 판이 남아 있으면 조건과 원문을 나란히 보고, 대표 프로필의 판정이 어떻게 달라지는지 볼 수 있습니다. 예전 글이 남아 있지 않은 공고는 &lsquo;이전 판
        없음&rsquo;으로 보입니다.
      </div>
      <section className="panel">
        <div className="row" style={{ marginTop: 0 }}>
          <button type="button" className={state === "" ? "primary" : ""} onClick={() => (setState(""), setPage(1))}>
            전체 {all.toLocaleString()}
          </button>
          {Object.entries(data?.states ?? {}).map(([k, label]) => (
            <button key={k} type="button" className={state === k ? "primary" : ""} onClick={() => (setState(k), setPage(1))}>
              {label} {(counts[k] ?? 0).toLocaleString()}
            </button>
          ))}
        </div>
        <div className="row">
          <input placeholder="공고 이름이나 ID" value={q} maxLength={100} onChange={(e) => (setQ(e.target.value), setPage(1))} aria-label="공고 이름이나 ID 검색" />
          <label className="check">
            <input type="checkbox" checked={openOnly} onChange={(e) => (setOpenOnly(e.target.checked), setPage(1))} />
            모집 중만
          </label>
          <span style={{ flex: 1 }} />
          <button type="button" onClick={() => load()} disabled={busy}>
            {busy ? "불러오는 중…" : "다시 불러오기"}
          </button>
        </div>
        {error && <ErrorBanner onRetry={() => load()}>{error}</ErrorBanner>}
        {data?.partial && <div className="banner">검수 큐를 읽지 못해 &lsquo;검수 당시 원문만 있음&rsquo; 공고가 빠져 있습니다.</div>}
        {data && data.total === 0 && (
          <div className="muted" style={{ marginTop: 12 }}>
            {state || openOnly || q.trim() ? "조건에 맞는 공고가 없습니다." : "바뀐 공고가 없습니다."}
          </div>
        )}
        {data && data.total > 0 && (
          <>
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table className="review-list change-list">
                <thead>
                  <tr>
                    <th>공고</th>
                    <th>바뀐 항목</th>
                    <th>이전 판</th>
                    <th>확인한 때</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((it) => (
                    <tr key={it.notice_id}>
                      <td>
                        <Link href={`/admin/changes/${encodeURIComponent(it.notice_id)}`}>{it.title || it.notice_id}</Link>
                        <div className="muted">
                          {SOURCE[it.source_system ?? ""] ?? it.source_system} · {it.notice_id} · {it.is_open ? "모집 중" : "마감"}
                        </div>
                      </td>
                      <td>{it.changed.length ? it.changed.join(", ") : <span className="muted">알 수 없음</span>}</td>
                      <td>
                        <span className={`badge ${STATE_CLASS[it.state] ?? ""}`}>{data.states[it.state] ?? it.state}</span>
                        {it.versions > 1 && <div className="muted">{it.versions}판</div>}
                      </td>
                      <td>{it.detected_at ? when(it.detected_at) : <span className="muted">알 수 없음</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} pages={Math.ceil(data.total / PAGE)} onChange={setPage} disabled={busy} label="공고 변경 쪽 이동" />
          </>
        )}
      </section>
    </main>
  );
}
