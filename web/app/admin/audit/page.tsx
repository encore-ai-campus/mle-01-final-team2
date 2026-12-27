"use client";
// 감사 로그(M-06, FR-N12). 관리자만 본다. 운영자·검수자가 바꾼 일과 거절된 관리자 접근을 최근 순으로 보인다.
// 사용자 ID·행동·대상 ID만 있고 이메일이나 내용은 없다. 고치거나 지울 수 없다.
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import AdminNav from "@/components/AdminNav";
import ErrorBanner from "@/components/ErrorBanner";
import Pager from "@/components/Pager";
import { apiFetch } from "@/lib/auth";
import { caughtMessage, errorMessage } from "@/lib/labels";

import "../ops.css";

type Item = {
  id: string;
  actor_id: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  allowed: boolean;
  created_at: string;
};
type ListRes = { total: number; items: Item[]; actions: Record<string, string>; persistent: boolean };

const PAGE = 50;
const TARGET: Record<string, string> = { notice: "공고", report: "제보", job: "작업", route: "접근한 주소", review_queue: "검수 큐", engine: "판정 엔진", user: "사용자" };

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "medium", timeZone: "Asia/Seoul" });
}

function Target({ it }: { it: Item }) {
  const label = it.target_type ? (TARGET[it.target_type] ?? it.target_type) : "";
  if (it.target_type === "notice" && it.target_id) {
    return (
      <>
        {label} <Link href={`/admin/reviews/${encodeURIComponent(it.target_id)}`}>{it.target_id}</Link>
      </>
    );
  }
  return (
    <>
      {label} {it.target_id && <span className="audit-id">{it.target_id}</span>}
    </>
  );
}

export default function AuditLogPage() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [action, setAction] = useState("");
  const [allowed, setAllowed] = useState("");
  const [actor, setActor] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ListRes | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // 고르기 목록은 처음 받은 것을 계속 쓴다(불러오기에 실패해도 고른 값이 사라지지 않게)
  const [actions, setActions] = useState<Record<string, string>>({});

  const load = useCallback(() => {
    const p = new URLSearchParams({ offset: String((page - 1) * PAGE), limit: String(PAGE) });
    if (from) p.set("from", from);
    if (to) p.set("to", to);
    if (action) p.set("action", action);
    if (allowed) p.set("allowed", allowed);
    if (actor) p.set("actor", actor);
    let stale = false;
    setBusy(true);
    setError("");
    apiFetch(`/api/admin/audit-logs?${p}`)
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (!r.ok) throw new Error(errorMessage(d, r.status));
        if (stale) return;
        setData(d);
        setActions(d.actions);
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
      stale = true; // 필터를 빨리 바꾸면 먼저 보낸 요청의 답은 버린다
    };
  }, [from, to, action, allowed, actor, page]);

  useEffect(() => load(), [load]);

  const pick = (set: (v: string) => void) => (v: string) => {
    set(v);
    setPage(1);
  };
  const filtered = !!(from || to || action || allowed || actor);
  return (
    <main>
      <h1>운영 · 감사 로그</h1>
      <AdminNav />
      <div className="muted">
        운영자와 검수자가 바꾼 일, 그리고 권한이 없어 거절된 접근입니다. 사용자 ID와 행동, 대상 ID만 남기며 고치거나 지울 수 없습니다. 날짜는 한국 시각입니다.
      </div>
      <section className="panel">
        <div className="row audit-filters" style={{ marginTop: 0 }}>
          <label>
            시작 날짜
            <input type="date" value={from} max={to || undefined} onChange={(e) => pick(setFrom)(e.target.value)} />
          </label>
          <label>
            끝 날짜
            <input type="date" value={to} min={from || undefined} onChange={(e) => pick(setTo)(e.target.value)} />
          </label>
          <label>
            행동
            <select value={action} onChange={(e) => pick(setAction)(e.target.value)}>
              <option value="">전체</option>
              {Object.entries(actions).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            허용 여부
            <select value={allowed} onChange={(e) => pick(setAllowed)(e.target.value)}>
              <option value="">전체</option>
              <option value="true">허용</option>
              <option value="false">거절</option>
            </select>
          </label>
          <button type="button" onClick={() => load()} disabled={busy}>
            {busy ? "불러오는 중…" : "다시 불러오기"}
          </button>
        </div>
        {actor && (
          <div className="row">
            <span className="muted">사용자 {actor}의 기록만 보는 중</span>
            <button type="button" className="link" onClick={() => pick(setActor)("")}>
              모두 보기
            </button>
          </div>
        )}
        {error && <ErrorBanner onRetry={() => load()}>{error}</ErrorBanner>}
        {data && !data.persistent && (
          <div className="banner">서버 메모리에만 있는 기록입니다. 로컬 개발이거나 저장소 설정이 없을 때이며, 서버를 끄면 사라집니다.</div>
        )}
        {data && data.total === 0 && (
          <div className="muted" style={{ marginTop: 12 }}>
            {filtered ? "조건에 맞는 기록이 없습니다." : "아직 기록이 없습니다."}
          </div>
        )}
        {data && data.total > 0 && (
          <>
            <div className="muted" style={{ marginTop: 12 }}>
              {data.items.length > 0
                ? `${data.total.toLocaleString()}건 중 ${((page - 1) * PAGE + 1).toLocaleString()}–${((page - 1) * PAGE + data.items.length).toLocaleString()}`
                : `${data.total.toLocaleString()}건`}
            </div>
            <div className="table-wrap">
              <table className="review-list audit-list">
                <thead>
                  <tr>
                    <th>시각</th>
                    <th>행동</th>
                    <th>대상</th>
                    <th>결과</th>
                    <th>사용자 ID</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((it) => (
                    <tr key={it.id}>
                      <td>{when(it.created_at)}</td>
                      <td>{data.actions[it.action] ?? it.action}</td>
                      <td>
                        <Target it={it} />
                      </td>
                      <td>
                        <span className={`badge ${it.allowed ? "ELIGIBLE" : "NOT_ELIGIBLE"}`}>{it.allowed ? "✓ 허용" : "✕ 거절"}</span>
                      </td>
                      <td>
                        {it.actor_id ? (
                          <button type="button" className="link audit-id" title="이 사용자의 기록만 보기" onClick={() => pick(setActor)(it.actor_id as string)}>
                            {it.actor_id}
                          </button>
                        ) : (
                          <span className="muted">개발용 계정</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} pages={Math.ceil(data.total / PAGE)} onChange={setPage} disabled={busy} label="감사 로그 쪽 이동" />
          </>
        )}
      </section>
    </main>
  );
}
