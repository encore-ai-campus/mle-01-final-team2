"use client";
// 메일 알림 수신 거부 화면(알림 메일 아래 '메일 알림 끄기' 링크). 로그인 없이 단추 한 번으로 끈다.
// 링크를 여는 것만으로는 끄지 않는다(메일 보안 검사기가 미리 열 수 있다). 사용자 결정(2026-12-03, 팀 검토 전)
import Link from "next/link";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";

import { caughtMessage } from "@/lib/labels";

function Unsubscribe() {
  const t = useSearchParams().get("t") ?? "";
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  const [msg, setMsg] = useState("");

  const off = async () => {
    setState("busy");
    try {
      const r = await fetch(`/api/alerts/unsubscribe?t=${encodeURIComponent(t)}`, { method: "POST", cache: "no-store" });
      if (r.ok) {
        setState("done");
        return;
      }
      const d = await r.json().catch(() => null);
      setMsg(d?.detail?.error?.message ?? d?.error?.message ?? "알림을 끄지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
      setState("error");
    } catch (e) {
      setMsg(caughtMessage(e, true));
      setState("error");
    }
  };

  if (!t) {
    return <p className="muted">링크에 수신 거부 정보가 없습니다. 메일의 &lsquo;메일 알림 끄기&rsquo; 링크로 다시 들어오거나 마이페이지에서 끄세요.</p>;
  }
  if (t === "preview") {
    return <p className="muted">견본 메일의 링크입니다. 실제 알림 메일에서는 이 단추로 알림이 꺼집니다.</p>;
  }
  if (state === "done") {
    return (
      <p role="status">
        메일 알림을 껐습니다. 더 이상 알림 메일을 보내지 않습니다. 다시 받으려면 <Link href="/my/alerts">마이페이지 메일 알림</Link>에서 켜세요.
      </p>
    );
  }
  return (
    <>
      <p>지원각 메일 알림(관심 공고 마감·새 공고 추천·서류 갱신)을 끕니다. 로그인하지 않아도 됩니다.</p>
      <button type="button" className="primary" onClick={off} disabled={state === "busy"}>
        {state === "busy" ? "끄는 중…" : "메일 알림 끄기"}
      </button>
      {state === "error" && (
        <p className="muted" role="alert">
          {msg} <Link href="/my/alerts">마이페이지 메일 알림</Link>에서도 끌 수 있습니다.
        </p>
      )}
    </>
  );
}

export default function UnsubscribePage() {
  return (
    <main className="legal" style={{ margin: "32px auto", padding: "0 16px" }}>
      <h1>메일 알림 끄기</h1>
      <Suspense fallback={<p className="muted">불러오는 중…</p>}>
        <Unsubscribe />
      </Suspense>
    </main>
  );
}
