"use client";
// 메일 알림 설정(★ 관심 공고 탭). 사용자 결정(2026-12-02, 팀 검토 전).
// 관심 공고 마감 알림(마감 N일 전)과 새 공고 알림(고른 저장 조건의 지역과 신청 자격)을 로그인 계정 이메일로 받는다. 발송은 서버 도구(tools/send_alerts.py)가 한다.
// 메일을 켤 때는 동의 문구를 읽고 체크해야 저장된다. 서버 저장을 못 쓰면(503) 안내만 보인다.
import Link from "next/link";
import { useEffect, useState } from "react";

import ErrorBanner from "@/components/ErrorBanner";
import { apiFetch, useAuth } from "@/lib/auth";
import { caughtMessage, day, errorMessage } from "@/lib/labels";

type Cond = { id: string; name: string | null; kind: string | null };
type Alerts = {
  email_enabled: boolean;
  deadline_days: number;
  new_notices: boolean;
  new_notice_frequency?: "daily" | "weekly" | null; // null이면 서버가 아직 고를 수 없다(매일)
  condition_id: string | null;
  consent_at: string | null;
  updated_at: string | null;
  conditions: Cond[];
};
type Draft = Pick<Alerts, "email_enabled" | "deadline_days" | "new_notices" | "new_notice_frequency" | "condition_id">;

const DAYS = [1, 2, 3, 5, 7, 14, 30];

export default function AlertSettings() {
  const { ready, session } = useAuth();
  const [cur, setCur] = useState<Alerts | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [agree, setAgree] = useState(false);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [tries, setTries] = useState(0);

  useEffect(() => {
    if (!session) return;
    let alive = true;
    setError("");
    apiFetch("/api/me/alerts")
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (!alive) return;
        if (!r.ok) setError(errorMessage(d, r.status));
        else {
          setCur(d as Alerts);
          setDraft({ email_enabled: d.email_enabled, deadline_days: d.deadline_days, new_notices: d.new_notices, new_notice_frequency: d.new_notice_frequency ?? null, condition_id: d.condition_id });
        }
      })
      .catch((e) => alive && setError(caughtMessage(e)));
    return () => {
      alive = false;
    };
  }, [session, tries]);

  if (!ready) return null;
  if (!session)
    return (
      <div className="panel muted">
        <Link href="/login">로그인</Link>하면 관심 공고를 내 계정에 저장해 다른 기기에서도 보고, 마감·새 공고 메일 알림을 받을 수 있습니다.
      </div>
    );
  if (error)
    return (
      <ErrorBanner onRetry={() => setTries((n) => n + 1)}>메일 알림 설정을 불러오지 못했습니다: {error}</ErrorBanner>
    );
  if (!cur || !draft) return <div className="panel muted">메일 알림 설정을 불러오는 중…</div>;

  const turningOn = draft.email_enabled && !cur.email_enabled;
  const save = async () => {
    setBusy(true);
    setMsg("");
    try {
      const r = await apiFetch("/api/me/alerts", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(draft) });
      const d = await r.json().catch(() => null);
      if (!r.ok) setMsg(errorMessage(d, r.status));
      else {
        setCur(d as Alerts);
        setAgree(false);
        setMsg("저장했습니다.");
      }
    } catch (e) {
      setMsg(caughtMessage(e, true));
    } finally {
      setBusy(false);
    }
  };
  const set = (p: Partial<Draft>) => {
    setDraft({ ...draft, ...p });
    setMsg("");
  };

  return (
    <section className="panel">
      <h2>
        메일 알림 <span className="muted">{cur.email_enabled ? `켜짐 · 동의 ${day(cur.consent_at)}` : "꺼짐"}</span>
      </h2>
      <div className="row">
        <label className="check">
          <input type="checkbox" checked={draft.email_enabled} onChange={(e) => set({ email_enabled: e.target.checked })} />
          메일 알림 받기
        </label>
      </div>
      {turningOn && (
        <div className="banner info">
          <div>
            메일 알림을 켜면 로그인한 계정의 이메일 주소로 관심 공고 마감 알림과(고르면) 새 공고 알림을 보냅니다. 이메일 주소는 따로 저장하지
            않고 보낼 때 로그인 정보에서 읽으며, 보낸 기록(알림 종류·공고 번호·시각)만 남깁니다. 언제든 여기서 끌 수 있고, 끄면 동의도 거둔
            것으로 봅니다.
          </div>
          <label className="check">
            <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
            위 내용을 읽었고 메일 알림 수신에 동의합니다
          </label>
        </div>
      )}
      <div className="row">
        <label>
          관심 공고 마감 알림
          <select value={draft.deadline_days} onChange={(e) => set({ deadline_days: Number(e.target.value) })} disabled={!draft.email_enabled}>
            {DAYS.map((d) => (
              <option key={d} value={d}>
                마감 {d}일 전부터
              </option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={draft.new_notices} onChange={(e) => set({ new_notices: e.target.checked })} disabled={!draft.email_enabled} />
          새 공고 알림(한 번에 최대 10건)
        </label>
        {draft.new_notices && cur.new_notice_frequency && (
          <label>
            새 공고 알림 주기
            <select
              value={draft.new_notice_frequency ?? "daily"}
              onChange={(e) => set({ new_notice_frequency: e.target.value as "daily" | "weekly" })}
              disabled={!draft.email_enabled}
            >
              <option value="daily">매일</option>
              <option value="weekly">주 1회(월요일)</option>
            </select>
          </label>
        )}
        {draft.new_notices &&
          (cur.conditions.length > 0 ? (
            <label>
              새 공고를 거를 조건(지역이 다르거나 조건상 신청할 수 없는 공고는 빼고, 확인이 필요한 공고는 보냅니다)
              <select value={draft.condition_id ?? ""} onChange={(e) => set({ condition_id: e.target.value || null })} disabled={!draft.email_enabled}>
                <option value="">거르지 않기</option>
                {cur.conditions.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name ?? "이름 없는 조건"}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <span className="muted">내 계정에 저장한 조건이 없어 새 공고를 거르지 않고 알립니다. 마이페이지에서 조건을 계정에 저장하면 고를 수 있습니다.</span>
          ))}
      </div>
      <div className="row">
        <button type="button" className="primary" onClick={save} disabled={busy || (turningOn && !agree)}>
          {busy ? "저장 중…" : "알림 설정 저장"}
        </button>
        {msg && <span className="muted">{msg}</span>}
      </div>
      <div className="muted">알림은 하루 한 번, 보낼 공고가 있을 때만 보냅니다. 새 공고 알림을 주 1회로 골라도 관심 공고 마감 알림은 날짜를 놓치지 않게 매일 확인해 보냅니다. 주 1회도 한 번에 최대 10건이라 매일 받을 때보다 빠지는 공고가 많을 수 있습니다. 자격 판정은 공고 원문을 기준으로 직접 확인하세요.</div>
    </section>
  );
}
