"use client";
// 상담 이력 저장(선택 동의)을 켜고 끄는 칸. 마이페이지 상담 이력 화면 위에 둔다
import { useEffect, useState } from "react";

import { useAuth } from "@/lib/auth";
import { loadConsents, saveConsents } from "@/lib/consent";
import { caughtMessage, errorMessage } from "@/lib/labels";

export default function ChatStoreConsent() {
  const { session } = useAuth();
  const uid = session?.user.id;
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    if (!uid) return;
    let alive = true;
    void loadConsents().then((c) => alive && setOn(c && !c.required ? c.store_conversations : null));
    return () => {
      alive = false;
    };
  }, [uid]);
  if (on === null) return null; // 서버 저장을 쓰지 않거나 상태를 모르면 보이지 않는다
  const change = async (next: boolean) => {
    setBusy(true);
    setMsg("");
    try {
      const r = await saveConsents(next);
      if (!r.ok) return setMsg(errorMessage(await r.json().catch(() => null), r.status));
      setOn(next);
      setMsg(next ? "앞으로의 상담을 계정에 저장합니다." : "앞으로의 상담은 이 브라우저에만 남습니다. 이미 저장된 이력은 아래에서 지울 수 있습니다.");
    } catch (e) {
      setMsg(caughtMessage(e, true));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel">
      <label className="check">
        <input type="checkbox" checked={on} disabled={busy} onChange={(e) => void change(e.target.checked)} />
        상담 이력을 내 계정에 저장(선택)
      </label>
      <div className="muted" role="status">
        {msg || (on ? "질문과 답변을 계정에 저장해 다른 기기에서도 볼 수 있습니다." : "지금은 상담 이력을 이 브라우저에만 둡니다.")}
      </div>
    </section>
  );
}
