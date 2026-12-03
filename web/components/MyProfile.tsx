"use client";
// 마이페이지의 '내 기업 조건' 관리(2026-12-03 사용자 결정, 팀 검토 전).
// 공고 찾기와 같은 조건(ProfileFields)을 여기서 고치고 저장한다. 서버에는 보내지 않는다(Supabase 표 없음):
// '이번 탭에 쓰기'는 브라우저 탭(sessionStorage), '이 기기에 저장'은 이 브라우저(localStorage)에만 둔다.
import Link from "next/link";
import { useEffect, useState } from "react";

import ProfileFields from "@/components/ProfileFields";
import { day } from "@/lib/labels";
import { clearCondition, loadCondition, saveCondition } from "@/lib/local";
import { EMPTY_PROFILE, isEmptyProfile, isIndividual, loadProfile, saveProfile, type ProfileForm } from "@/lib/profile";

export default function MyProfile() {
  const [form, setForm] = useState<ProfileForm>(EMPTY_PROFILE);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [note, setNote] = useState("");

  useEffect(() => {
    const saved = loadCondition();
    setSavedAt(saved?.saved_at ?? null);
    // 지금 탭에서 쓰던 조건이 먼저, 없으면 이 기기에 저장한 조건
    const p = loadProfile() ?? saved?.form ?? null;
    if (p) setForm(p);
  }, []);

  function applyHere() {
    saveProfile(form);
    setNote("공고 찾기에 이 조건을 넣었습니다(탭을 닫으면 사라집니다).");
  }
  function storeHere() {
    saveProfile(form);
    const ok = saveCondition(form);
    if (ok) setSavedAt(new Date().toISOString());
    setNote(ok ? "이 기기 브라우저에 조건을 저장했습니다. 서버로는 보내지 않습니다." : "이 브라우저에서는 저장할 수 없습니다(사생활 보호 모드 등).");
  }
  function forget() {
    clearCondition();
    setSavedAt(null);
    setNote("이 기기에 저장한 조건을 지웠습니다.");
  }
  function reset() {
    setForm(EMPTY_PROFILE);
    saveProfile(EMPTY_PROFILE);
    setNote("입력한 조건을 모두 비웠습니다.");
  }

  return (
    <section className="panel">
      <div className="muted">
        공고 찾기와 공고 상세 판정에 쓰는 조건입니다. 비워 둔 칸은 &lsquo;모름&rsquo;으로 보고 &lsquo;확인 필요&rsquo;로 남깁니다.
        {savedAt ? ` 이 기기에 ${day(savedAt)} 저장한 조건이 있습니다.` : " 이 기기에 저장한 조건은 없습니다."}
      </div>
      <ProfileFields form={form} onChange={setForm} />
      {isIndividual(form) && (
        <div className="muted" style={{ marginTop: 6 }}>
          개인(예비창업자)으로 보고, 공고 찾기에서 개인이 신청할 수 있는 공고만 먼저 보여 줍니다.
        </div>
      )}
      <div className="row">
        <button type="button" className="primary" onClick={storeHere}>
          이 기기에 저장
        </button>
        <button type="button" onClick={applyHere}>
          이번 탭에만 쓰기
        </button>
        {savedAt && (
          <button type="button" className="link" onClick={forget}>
            저장한 조건 지우기
          </button>
        )}
        {!isEmptyProfile(form) && (
          <button type="button" className="link" onClick={reset}>
            모두 비우기
          </button>
        )}
        <span style={{ flex: 1 }} />
        <Link href="/" onClick={() => saveProfile(form)}>
          이 조건으로 공고 찾기 →
        </Link>
      </div>
      {note && (
        <div className="muted" role="status">
          {note}
        </div>
      )}
    </section>
  );
}
