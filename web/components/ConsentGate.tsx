"use client";
// 첫 이용 동의(WBS F1.3, SCR-00-1). 로그인한 사용자가 필수 두 가지에 동의하기 전에는 이 창이 화면을 덮는다.
// 동의하지 않으면 로그아웃하고, 로그인 없이 볼 수 있는 화면은 그대로 쓴다. 서버도 동의 전에는 저장 기능을 막는다(api/dependencies/consent.py).
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { signOut, useAuth } from "@/lib/auth";
import { CONSENT_EVENT, consentExempt, loadConsents, rememberConsent, rememberedConsent, saveConsents } from "@/lib/consent";
import { caughtMessage, errorMessage } from "@/lib/labels";

export default function ConsentGate() {
  const { session, me } = useAuth();
  const path = usePathname() ?? "";
  const uid = session && !me?.dev ? session.user.id : null;
  const [need, setNeed] = useState(false);
  const [asked, setAsked] = useState(0); // 서버가 '동의 필요'로 막으면 다시 확인한다
  const [returning, setReturning] = useState(false); // 전에 동의했는데 글이 바뀐 사용자
  const [terms, setTerms] = useState(false);
  const [privacy, setPrivacy] = useState(false);
  const [chats, setChats] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const again = () => {
      rememberConsent(null);
      setAsked((n) => n + 1);
    };
    window.addEventListener(CONSENT_EVENT, again);
    return () => window.removeEventListener(CONSENT_EVENT, again);
  }, []);

  useEffect(() => {
    setNeed(false);
    if (!uid || rememberedConsent(uid)) return;
    let alive = true;
    void loadConsents().then((c) => {
      if (!alive || !c) return;
      if (!c.required) return rememberConsent(uid);
      setReturning(c.terms && c.privacy);
      setChats(c.store_conversations);
      setNeed(true);
    });
    return () => {
      alive = false;
    };
  }, [uid, asked]);

  const show = need && !!uid && !consentExempt(path);
  useEffect(() => {
    const d = dialog.current;
    if (show && d && !d.open) d.showModal();
  }, [show]);
  if (!show) return null;

  const agree = async () => {
    setBusy(true);
    setMsg("");
    try {
      const r = await saveConsents(chats);
      if (!r.ok) return setMsg(errorMessage(await r.json().catch(() => null), r.status));
      rememberConsent(uid);
      window.location.reload(); // 동의 전에 막혔던 관심 공고·조건·상담 이력을 새로 읽는다
    } catch (e) {
      setMsg(caughtMessage(e, true));
    } finally {
      setBusy(false);
    }
  };
  const leave = async () => {
    setBusy(true);
    await signOut().catch(() => undefined);
    window.location.assign("/");
  };

  return (
    <dialog ref={dialog} className="consent" aria-labelledby="consent-title" onCancel={(e) => e.preventDefault()}>
      <h2 id="consent-title">이용 전에 확인해 주세요</h2>
      <p className="muted">{returning ? "안내 글이 바뀌어 다시 한 번 확인을 받습니다." : "로그인한 뒤 처음 한 번만 묻습니다."} 선택 항목은 동의하지 않아도 다른 기능을 그대로 쓸 수 있습니다.</p>

      <label className="check consent-item">
        <input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} />
        <span>
          <b>[필수] 서비스 이용 안내</b>
          <span className="muted">
            판정은 참고용이며 선정을 보장하지 않습니다. 신청 전에 공고 원문을 확인해야 합니다.{" "}
            <Link href="/terms" target="_blank">
              전체 보기
            </Link>
          </span>
        </span>
      </label>
      <label className="check consent-item">
        <input type="checkbox" checked={privacy} onChange={(e) => setPrivacy(e.target.checked)} />
        <span>
          <b>[필수] 개인정보 수집·이용</b>
          <span className="muted">
            항목: 이메일 주소, 로그인 방식, 관심 공고와 신청 메모(직접 넣은 경우) · 목적: 로그인과 신청 준비 관리 · 보관: 지우거나 탈퇴할 때까지.{" "}
            <Link href="/privacy" target="_blank">
              처리방침 보기
            </Link>
          </span>
        </span>
      </label>
      <label className="check consent-item">
        <input type="checkbox" checked={chats} onChange={(e) => setChats(e.target.checked)} />
        <span>
          <b>[선택] 챗봇 상담 이력 저장</b>
          <span className="muted">질문과 답변을 계정에 저장해 다른 기기에서도 다시 봅니다. 동의하지 않으면 이 브라우저에만 남습니다.</span>
        </span>
      </label>
      <p className="muted">기업 조건 저장, 서류 보관, 메일 알림은 그 기능을 처음 쓸 때 따로 묻습니다.</p>

      {msg && (
        <div className="error" role="alert">
          {msg}
        </div>
      )}
      <div className="row consent-actions">
        <button type="button" onClick={leave} disabled={busy}>
          동의하지 않고 로그아웃
        </button>
        <button type="button" className="primary" onClick={agree} disabled={busy || !terms || !privacy}>
          {busy ? "처리 중…" : "동의하고 시작"}
        </button>
      </div>
      <p className="muted consent-foot">
        계정을 지우려면 <Link href="/my/account">회원 탈퇴</Link>로 가세요. 탈퇴는 동의하지 않아도 할 수 있습니다.
      </p>
    </dialog>
  );
}
