"use client";
// 마이페이지 맨 아래 '회원 탈퇴'(2026-12-04 사용자 결정, 팀 검토 전). '탈퇴'를 직접 입력해야 단추가 켜진다.
// 서버가 감사 로그 1줄 → 서류 파일 → 계정 순서로 지우고(조건·이력 등은 DB가 함께 지움), 끝나면 로그아웃하고 이 기기 저장도 비운다.
import { useState } from "react";

import { apiFetch, signOut } from "@/lib/auth";
import { caughtMessage, errorMessage } from "@/lib/labels";

const WORD = "탈퇴";

function clearLocal() {
  try {
    for (const s of [window.localStorage, window.sessionStorage]) {
      for (const k of Object.keys(s)) if (k.startsWith("jiwongak.")) s.removeItem(k);
    }
  } catch {
    /* 저장소를 못 쓰는 브라우저는 그대로 둔다 */
  }
}

export default function DeleteAccount() {
  const [open, setOpen] = useState(false);
  const [word, setWord] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function go() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await apiFetch("/api/me/account", {
        method: "DELETE",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ confirm: word }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => null);
        setMsg(errorMessage(j, r.status));
        return;
      }
      clearLocal();
      await signOut().catch(() => undefined);
      setDone(true);
    } catch (e) {
      setMsg(caughtMessage(e, true));
    } finally {
      setBusy(false);
    }
  }

  if (done)
    return (
      <section className="panel">
        탈퇴가 끝났습니다. 계정과 저장된 정보를 모두 지웠습니다. <a href="/">첫 화면으로</a>
      </section>
    );

  return (
    <section className="panel danger-zone">
      {!open ? (
        <div className="row">
          <span className="muted">계정과 저장한 조건·서류·상담 이력·관심 공고·알림 설정을 모두 지웁니다.</span>
          <button type="button" className="link" onClick={() => setOpen(true)}>
            회원 탈퇴
          </button>
        </div>
      ) : (
        <div>
          <p style={{ marginTop: 0 }}>
            탈퇴하면 <b>되돌릴 수 없습니다.</b> 계정, 내 기업 조건, 필수 서류 파일, 상담 이력, 관심 공고, 메일 알림 설정과 보낸 기록이 바로
            지워집니다. 감사 기록에는 &lsquo;탈퇴함&rsquo;(사용자 ID·시각)만 남습니다.
          </p>
          <label>
            계속하려면 <b>{WORD}</b>를 입력하세요{" "}
            <input value={word} onChange={(e) => setWord(e.target.value)} aria-label="확인 단어" style={{ width: 90 }} />
          </label>
          <div className="row card-actions">
            <button type="button" className="btn danger" disabled={busy || word.trim() !== WORD} onClick={go}>
              {busy ? "지우는 중…" : "탈퇴하기"}
            </button>
            <button
              type="button"
              className="link"
              onClick={() => {
                setOpen(false);
                setWord("");
                setMsg(null);
              }}
            >
              취소
            </button>
          </div>
          {msg && <div className="error">{msg}</div>}
        </div>
      )}
    </section>
  );
}
