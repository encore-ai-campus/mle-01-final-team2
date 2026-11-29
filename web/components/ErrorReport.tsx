"use client";
// EX-03 "오류 제보" 폼. 임시 저장(R-1, 사용자 결정 2026-11-29, 팀 검토 전): API가 서버 로컬 파일에 남긴다. 받을 곳은 팀이 정한다.
import { useState } from "react";

import { apiFetch } from "@/lib/auth";
import { errorMessage } from "@/lib/labels";

const KINDS: [string, string][] = [
  ["REQ_PARSE", "조건 해석이 틀림"],
  ["SOURCE_MISSING", "원문에 있는데 빠짐"],
  ["VERDICT_WRONG", "판정 결과가 틀림"],
  ["OTHER", "기타"],
];

export default function ErrorReport({
  noticeId,
  evaluationId,
  reasonCodes,
  onClose,
}: {
  noticeId: string;
  evaluationId?: string;
  reasonCodes?: string[];
  onClose: () => void;
}) {
  const [kind, setKind] = useState("REQ_PARSE");
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [done, setDone] = useState("");
  const [error, setError] = useState("");

  async function send(ev: React.FormEvent) {
    ev.preventDefault();
    setSending(true);
    setError("");
    try {
      const r = await apiFetch(`/api/notices/${encodeURIComponent(noticeId)}/reports`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ kind, message, evaluation_id: evaluationId ?? null, reason_codes: reasonCodes ?? [] }),
      });
      const d = await r.json().catch(() => null);
      if (r.ok) setDone(`${d?.note ?? "제보를 받았습니다."} 접수 번호 ${d?.report_id ?? ""}`);
      else setError(r.status === 502 ? "API 서버에 닿지 않습니다. 잠시 뒤 다시 보내 주세요." : errorMessage(d, r.status));
    } catch {
      setError("API 서버에 닿지 않습니다. 잠시 뒤 다시 보내 주세요.");
    } finally {
      setSending(false);
    }
  }

  if (done)
    return (
      <div className="panel report-form" role="status">
        <div>{done}</div>
        <div className="row status-actions">
          <button type="button" onClick={onClose}>
            닫기
          </button>
        </div>
      </div>
    );

  return (
    <form className="panel report-form" id="report-form" onSubmit={send}>
      <h3>오류 제보</h3>
      <div className="muted">어떤 점이 틀렸는지 알려 주세요. 이름·연락처·사업자번호 같은 개인정보는 적지 마세요.</div>
      <label>
        종류
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          {KINDS.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </label>
      <textarea value={message} onChange={(e) => setMessage(e.target.value)} maxLength={500} placeholder="예: 신청 자격의 '업력 7년 이내'가 조건에 빠졌습니다" />
      <div className="muted">{message.length}/500</div>
      {error && <div className="banner">{error}</div>}
      <div className="row status-actions">
        <button type="submit" className="primary" disabled={sending}>
          {sending ? "보내는 중…" : "보내기"}
        </button>
        <button type="button" onClick={onClose} disabled={sending}>
          닫기
        </button>
      </div>
    </form>
  );
}
