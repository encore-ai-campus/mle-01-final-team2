"use client";
// 한 공고의 이전 판과 새 판 비교(M-05). 판정 영향, 조건, 바뀐 항목, 자격 원문 순서로 보인다.
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import AdminNav from "@/components/AdminNav";
import ErrorBanner from "@/components/ErrorBanner";
import { apiFetch } from "@/lib/auth";
import { caughtMessage, errorMessage, safeUrl, SOURCE, verdictView } from "@/lib/labels";

import "../../ops.css";

type Cell = { text: string; evidence: string } | null;
type Verdict = { verdict: string; basic_met: boolean; reasons: string[] };
type Detail = {
  notice_id: string;
  title: string | null;
  source_system: string | null;
  detail_url: string | null;
  state: "STORED" | "REVIEW_ONLY" | "NONE";
  detected_at: string | null;
  version_id: string | null;
  newer: string;
  versions: { version_id: string; detected_at: string; changed: string[] }[];
  fields: { label: string; old: string | null; new: string | null }[];
  conditions: { change: string; label: string; layer: string; old: Cell; new: Cell }[];
  text: { op: "same" | "removed" | "added" | "skip"; text: string; count: number }[];
  text_compared: boolean;
  impact: { name: string; description: string; old: Verdict; new: Verdict; changed: boolean }[];
  as_of: string | null;
  basis: { old: string; new: string } | null;
  notes: string[];
};

const CHANGE: Record<string, { text: string; cls: string }> = {
  CHANGED: { text: "↔ 바뀜", cls: "NEEDS_CHECK" },
  REMOVED: { text: "− 삭제", cls: "NOT_ELIGIBLE" },
  ADDED: { text: "+ 추가", cls: "ELIGIBLE" },
  SAME: { text: "= 같음", cls: "" },
  NOT_COMPARED: { text: "비교 못 함", cls: "" },
};
const MARK = { same: " ", removed: "−", added: "+", skip: "" };
const SAID = { same: "", removed: "삭제: ", added: "추가: ", skip: "" };

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Seoul" });
}

function VerdictCell({ v }: { v: Verdict }) {
  const view = verdictView(v.verdict, v.basic_met);
  return (
    <>
      <span className={`badge ${view.key}`}>{view.mark}</span>
      {v.reasons.map((r) => (
        <div key={r} className="muted">
          {r}
        </div>
      ))}
    </>
  );
}

// 견줄 수 없는 줄의 빈칸은 조건이 없다는 뜻이 아니라 그 판에서 아직 읽지 않았다는 뜻이다
function ConditionCell({ c, unread }: { c: Cell; unread: boolean }) {
  if (!c) return <span className="muted">{unread ? "읽은 조건 없음" : "없음"}</span>;
  return (
    <>
      {c.text}
      {c.evidence && <div className="muted">근거: {c.evidence}</div>}
    </>
  );
}

export default function ChangeDetailPage() {
  const { id } = useParams<{ id: string }>();
  const noticeId = decodeURIComponent(id);
  const [version, setVersion] = useState("");
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    let stale = false;
    setError("");
    apiFetch(`/api/admin/changes/${encodeURIComponent(noticeId)}${version ? `?version=${encodeURIComponent(version)}` : ""}`)
      .then(async (r) => {
        const body = await r.json().catch(() => null);
        if (!r.ok) throw new Error(errorMessage(body, r.status));
        if (!stale) setD(body);
      })
      .catch((e: Error) => {
        if (stale) return;
        setD(null);
        setError(caughtMessage(e));
      });
    return () => {
      stale = true;
    };
  }, [noticeId, version]);

  useEffect(() => load(), [load]);

  const moved = d?.impact.filter((x) => x.changed).length ?? 0;
  const newer = d?.newer ?? "새 판";
  return (
    <main>
      <h1>운영 · 공고 변경</h1>
      <AdminNav />
      <div className="row">
        <Link href="/admin/changes">← 목록</Link>
        <Link href={`/admin/reviews/${encodeURIComponent(noticeId)}`}>검수 큐에서 열기</Link>
      </div>
      {error && <ErrorBanner onRetry={() => load()}>{error}</ErrorBanner>}
      {!d && !error && <div className="muted">불러오는 중…</div>}
      {d && (
        <>
          <h2 className="change-title">{d.title || d.notice_id}</h2>
          <div className="muted">
            {SOURCE[d.source_system ?? ""] ?? d.source_system} · {d.notice_id}
            {d.detected_at && ` · ${when(d.detected_at)}에 바뀐 것을 확인`}
            {d.detail_url && (
              <>
                {" · "}
                <a href={safeUrl(d.detail_url)} target="_blank" rel="noreferrer">
                  공고 원문 열기
                </a>
              </>
            )}
          </div>
          {d.versions.length > 1 && (
            <div className="row">
              <label>
                비교할 이전 판
                <select value={d.version_id ?? ""} onChange={(e) => setVersion(e.target.value)}>
                  {d.versions.map((v) => (
                    <option key={v.version_id} value={v.version_id}>
                      {when(v.detected_at)}에 바뀌기 전
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          {d.state === "NONE" && (
            <section className="panel">
              <h2>이전 판 없음</h2>
              <div className="muted">{d.notes.join(" ")}</div>
            </section>
          )}
          {d.state !== "NONE" &&
            d.notes.map((n) => (
              <div key={n} className="banner">
                {n}
              </div>
            ))}

          {d.impact.length > 0 && (
            <section className="panel">
              <div className="card-head">
                <h2>판정이 어떻게 달라지나</h2>
                <span className="muted">{moved > 0 ? `대표 프로필 ${d.impact.length}개 중 ${moved}개가 달라짐` : `대표 프로필 ${d.impact.length}개 모두 그대로`}</span>
              </div>
              <div className="table-wrap">
                <table className="review-list change-table">
                  <thead>
                    <tr>
                      <th>대표 프로필</th>
                      <th>이전 판</th>
                      <th>{newer}</th>
                      <th>변화</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.impact.map((p) => (
                      <tr key={p.name}>
                        <td>
                          {p.name}
                          <div className="muted">{p.description}</div>
                        </td>
                        <td>
                          <VerdictCell v={p.old} />
                        </td>
                        <td>
                          <VerdictCell v={p.new} />
                        </td>
                        <td>{p.changed ? <strong>달라짐</strong> : <span className="muted">그대로</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="muted">대표 프로필은 지어낸 신청자입니다. 실제 사용자의 조건은 쓰지 않습니다. 두 판 모두 지금 규칙과 {d.as_of} 기준으로 판정했습니다.</div>
            </section>
          )}

          {d.state !== "NONE" && (
            <section className="panel">
              <h2>조건 비교</h2>
              {d.basis && (
                <div className="muted">
                  본문 조건을 얻은 방법: 이전 판 {d.basis.old} / {newer} {d.basis.new}
                </div>
              )}
              {d.conditions.length === 0 ? (
                <div className="muted">비교할 조건이 없습니다.</div>
              ) : (
                <div className="table-wrap">
                  <table className="review-list change-table">
                    <thead>
                      <tr>
                        <th>조건</th>
                        <th>이전 판</th>
                        <th>{newer}</th>
                        <th>변화</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.conditions.map((c, i) => (
                        <tr key={i}>
                          <td>
                            {c.label}
                            <div className="muted">{c.layer === "form" ? "신청 양식 항목" : "본문"}</div>
                          </td>
                          <td>
                            <ConditionCell c={c.old} unread={c.change === "NOT_COMPARED"} />
                          </td>
                          <td>
                            <ConditionCell c={c.new} unread={c.change === "NOT_COMPARED"} />
                          </td>
                          <td>
                            <span className={`badge ${CHANGE[c.change]?.cls ?? ""}`}>{CHANGE[c.change]?.text ?? c.change}</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {d.fields.length > 0 && (
            <section className="panel">
              <h2>바뀐 항목</h2>
              <div className="table-wrap">
                <table className="review-list change-table">
                  <thead>
                    <tr>
                      <th>항목</th>
                      <th>바뀌기 전</th>
                      <th>바뀐 뒤</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.fields.map((f) => (
                      <tr key={f.label}>
                        <td>{f.label}</td>
                        <td className="change-long">{f.old ?? <span className="muted">없음</span>}</td>
                        <td className="change-long">{f.new ?? <span className="muted">없음</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {d.text_compared && (
            <section className="panel">
              <h2>자격 원문 비교</h2>
              {d.text.length === 0 ? (
                <div className="muted">자격 원문은 바뀌지 않았습니다.</div>
              ) : (
                <div className="diff">
                  {d.text.map((t, i) => (
                    <div key={i} className={`diff-line diff-${t.op}`}>
                      <span className="diff-mark" aria-hidden="true">
                        {MARK[t.op]}
                      </span>
                      <span>
                        {SAID[t.op] && <span className="sr-only">{SAID[t.op]}</span>}
                        {t.op === "skip" ? `바뀌지 않은 ${t.count}줄` : t.text}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </main>
  );
}
