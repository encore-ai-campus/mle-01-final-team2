"use client";
// 받은 알림 메일 이력(2026-12-29 멘토링, 팀 검토 전). 메일 한 통에 든 공고·서류를 종류별로 묶어 보인다.
import Link from "next/link";
import { useEffect, useState } from "react";

import ErrorBanner from "@/components/ErrorBanner";
import { groupMails, KIND_LABEL, type Delivery } from "@/lib/alertHistory";
import { apiFetch, useAuth } from "@/lib/auth";
import { caughtMessage, errorMessage } from "@/lib/labels";

const FIRST = 10;

export default function AlertHistory() {
  const { session } = useAuth();
  const [items, setItems] = useState<Delivery[] | null>(null);
  const [error, setError] = useState("");
  const [tries, setTries] = useState(0);
  const [all, setAll] = useState(false);
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    if (!session) return;
    let alive = true;
    setError("");
    apiFetch("/api/me/alert-deliveries", { cache: "no-store" })
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (!alive) return;
        if (r.status === 404) return setHidden(true); // 웹이 API보다 먼저 배포된 동안
        if (r.ok) setItems((d as { items: Delivery[] }).items);
        else setError(errorMessage(d, r.status));
      })
      .catch((e) => alive && setError(caughtMessage(e)));
    return () => {
      alive = false;
    };
  }, [session, tries]);
  if (!session || hidden) return null;
  if (error) return <ErrorBanner onRetry={() => setTries((n) => n + 1)}>받은 메일 이력을 불러오지 못했습니다: {error}</ErrorBanner>;
  if (!items) return <div className="panel muted">받은 메일 이력을 불러오는 중…</div>;
  const mails = groupMails(items);
  return (
    <section className="panel" aria-label="받은 메일 이력">
      <h2 style={{ marginTop: 0 }}>받은 메일 이력</h2>
      {mails.length === 0 ? (
        <div className="muted">아직 보낸 알림 메일이 없습니다. 메일을 보내면 보낸 날과 담긴 공고가 여기에 남습니다.</div>
      ) : (
        <ul className="mail-history">
          {(all ? mails : mails.slice(0, FIRST)).map((m) => (
            <li key={m.sent_at}>
              <details>
                <summary>
                  <strong>{m.when}</strong> <span>{m.summary}</span>
                  {m.failed && <span className="doc-stale">보내지 못함{m.retrying && " · 자동으로 다시 시도합니다"}</span>}
                </summary>
                {m.groups.map((g) => (
                  <div key={g.kind}>
                    <div className="muted">{KIND_LABEL[g.kind]}</div>
                    <ul>
                      {g.items.map((x, i) => (
                        <li key={x.notice_id ?? i}>
                          {x.notice_id ? <Link href={`/notices/${encodeURIComponent(x.notice_id)}`}>{x.title ?? "지금은 볼 수 없는 공고"}</Link> : <Link href="/my/docs">{x.title}</Link>}
                          {x.deadline && <span className="muted"> · 마감 {x.deadline.slice(0, 10)}</span>}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </details>
            </li>
          ))}
        </ul>
      )}
      {!all && mails.length > FIRST && (
        <button type="button" className="link" onClick={() => setAll(true)}>
          지난 메일 {mails.length - FIRST}통 더 보기
        </button>
      )}
      <div className="muted">최근 공고 200건까지 보입니다. 메일 본문은 저장하지 않고, 담긴 공고와 보낸 시각만 남깁니다.</div>
    </section>
  );
}
