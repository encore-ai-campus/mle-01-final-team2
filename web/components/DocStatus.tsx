"use client";
// 필수 서류 보유 확인(2026-12-29 멘토링, 팀 검토 전): 공고 글에서 찾은 제출 서류마다 '보유'인지 '추가 필요'인지 보이고 그 자리에서 올린다.
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { apiFetch } from "@/lib/auth";
import { DOC_ACCEPT, DOC_CAUTION, DOC_LABEL, docStates, requiredDocs, uploadDoc } from "@/lib/documents";

/** 없는 서류를 바로 올리는 단추. 서류 보관 동의 전이면 보관함 화면으로 보낸다 */
export function UploadDocButton({ uid, type }: { uid: string; type: string }) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; consent: boolean } | null>(null);
  return (
    <span className="doc-upload">
      <button type="button" className="link" disabled={busy} title={DOC_CAUTION[type]} onClick={() => input.current?.click()} aria-label={`${DOC_LABEL[type]} 올리기`}>
        {busy ? "올리는 중…" : "올리기"}
      </button>
      <input
        ref={input}
        type="file"
        hidden
        accept={DOC_ACCEPT}
        onChange={async (e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (!f || (DOC_CAUTION[type] && !window.confirm(`${DOC_CAUTION[type]}\n\n이 파일을 올릴까요?`))) return;
          setBusy(true);
          const r = await uploadDoc(uid, f, type);
          setBusy(false);
          setMsg(r.ok ? null : { text: r.message, consent: r.reason === "consent" });
        }}
      />
      {msg && (
        <span className="muted" role="status">
          {msg.text} {msg.consent && <Link href="/my/docs">보관함에서 동의하기</Link>}
        </span>
      )}
    </span>
  );
}

/** 관심 공고 '준비 중' 카드에 보이는 한 줄: 몇 개를 갖췄고 무엇이 더 필요한지 */
export function DocSummaryLine({ noticeId, have }: { noticeId: string; have: Map<string, string | null> | null }) {
  const [need, setNeed] = useState<string[] | null>(null);
  useEffect(() => {
    let alive = true;
    apiFetch(`/api/notices/${encodeURIComponent(noticeId)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { sections?: { section: string; text: string }[] } | null) => alive && d?.sections && setNeed(requiredDocs(d.sections)))
      .catch(() => undefined); // 못 읽으면 줄을 보이지 않는다. '제출 서류' 링크는 그대로 있다
    return () => {
      alive = false;
    };
  }, [noticeId]);
  if (!need?.length || !have) return null;
  const st = docStates(need, have);
  const missing = st.filter((x) => x.state === "missing");
  const old = st.filter((x) => x.state === "old");
  return (
    <div className={`app-docs${missing.length ? " missing" : ""}`}>
      서류 {need.length - missing.length}/{need.length} 보유
      {missing.length > 0 && <> · 추가 필요: {missing.map((x) => DOC_LABEL[x.type]).join(", ")}</>}
      {old.length > 0 && <> · 발급일 확인: {old.map((x) => DOC_LABEL[x.type]).join(", ")}</>}
    </div>
  );
}
