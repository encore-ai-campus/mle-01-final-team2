"use client";
// 마이페이지 '필수 서류' 보관함(2026-12-03 사용자 결정, 팀 검토 전).
// 브라우저가 로그인 토큰으로 Supabase Storage 비공개 버킷(user-documents)에 직접 올리고 받는다. API 서버를 거치지 않는다.
// 자기 폴더(<사용자 ID>/)만 보고 지울 수 있고, 올리기는 서류 저장 동의(consents.store_documents)가 있어야 한다(RLS,
// supabase/migrations/20261203200000_user_documents.sql). 원래 파일 이름·서류 종류는 경로에 넣어 새 표 없이 보여 준다(lib/documents.ts).
// 서류 종류는 공고 상세의 '제출 서류 확인' 카드가 보관함과 맞춰 볼 때 쓴다.
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { supabase, useAuth } from "@/lib/auth";
import {
  DOC_ACCEPT,
  DOC_CAUTION,
  DOC_LABEL,
  DOC_TYPES,
  downloadDoc,
  latestByType,
  listDocs,
  MAX_FILES,
  removeDoc,
  renewDays,
  staleDays,
  uploadDoc,
  type StoredDoc,
} from "@/lib/documents";
import { day } from "@/lib/labels";

type Doc = StoredDoc;

function sizeText(n: number | null): string {
  if (n == null) return "";
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round(n / 1024))}KB`;
}

export default function MyDocuments() {
  const { ready, enabled, session } = useAuth();
  const uid = session?.user.id ?? null;
  const [docs, setDocs] = useState<Doc[] | null>(null);
  const [consented, setConsented] = useState(false);
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [docType, setDocType] = useState("auto");
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    const sb = await supabase();
    if (!sb || !uid) return;
    const [list, consent] = await Promise.all([
      listDocs(uid),
      sb.from("consents").select("store_documents").eq("user_id", uid).maybeSingle(),
    ]);
    if (list === null) {
      setDocs([]);
      setNote("서류 목록을 불러오지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
    } else {
      setDocs(list);
    }
    setConsented(Boolean(consent.data?.store_documents));
  }, [uid]);

  useEffect(() => {
    if (uid) load();
  }, [uid, load]);

  async function upload(file: File) {
    if (!uid) return;
    setBusy(true);
    setNote("");
    const r = await uploadDoc(uid, file, docType, agree);
    setNote(r.message);
    if (r.ok) await load();
    setBusy(false);
    if (fileRef.current) fileRef.current.value = "";
  }

  async function download(d: Doc) {
    setNote(`'${d.name}'을(를) 받는 중…`);
    setNote((await downloadDoc(d)) ? "" : "서류를 내려받지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
  }

  async function remove(d: Doc) {
    setBusy(true);
    const ok = await removeDoc(d.path);
    setBusy(false);
    if (!ok) return setNote("서류를 지우지 못했습니다.");
    setNote(`'${d.name}'을(를) 지웠습니다.`);
    await load();
  }

  // 반년 갱신: 종류마다 가장 최근 파일만 본다(새로 올리면 옛 파일에는 표시하지 않는다)
  const latest = latestByType(docs ?? []);
  const renew = (d: Doc) => (latest.get(d.type) === d.at ? renewDays(d.type, d.at) : null);
  const toRenew = (docs ?? []).filter((d) => renew(d) != null);

  if (!ready) return <section className="panel muted">확인 중…</section>;
  if (!enabled || !session)
    return (
      <section className="panel muted">
        로그인하면 사업자등록증·재무제표 같은 자주 내는 서류를 계정에 보관하고 필요할 때 내려받을 수 있습니다.
      </section>
    );

  return (
    <section className="panel">
      <div className="muted">
        사업자등록증, 재무제표, 신분 확인 서류처럼 신청할 때마다 내는 서류를 보관합니다. 나만 볼 수 있는 비공개 보관함이고, 언제든 지울 수 있습니다.
        신분증·주민등록등·초본은 주민등록번호 뒷자리를 가린 사본만 올리세요.
        PDF·HWP·HWPX·DOCX·JPG·PNG, 한 파일 10MB, {MAX_FILES}개까지. 서류 종류를 정해 두면 공고 상세에서 제출 서류를 갖췄는지 맞춰 봅니다.
      </div>
      {toRenew.length > 0 && (
        <div className="doc-caution" role="note" style={{ marginTop: 8 }}>
          올린 지 반년이 지난 서류가 {toRenew.length}개 있습니다({toRenew.map((d) => DOC_LABEL[d.type]).join(", ")}). 새로 발급받아 다시 올려 주세요.{" "}
          <Link href="/my/alerts">메일 알림</Link>에서 갱신할 때를 메일로도 받을 수 있습니다.
        </div>
      )}
      {docs === null ? (
        <div className="muted" style={{ marginTop: 8 }}>
          불러오는 중…
        </div>
      ) : docs.length === 0 ? (
        <div className="muted" style={{ marginTop: 8 }}>
          보관한 서류가 없습니다.
        </div>
      ) : (
        <ul className="doc-list">
          {docs.map((d) => (
            <li key={d.path}>
              <button type="button" className="link" onClick={() => download(d)} title="내려받기">
                {d.name}
              </button>
              <span className="doc-type">{d.type ? DOC_LABEL[d.type] ?? "기타" : "기타"}</span>
              <span className="muted">
                {" "}
                {sizeText(d.size)}
                {d.at ? ` · ${day(d.at)}` : ""}
              </span>
              {renew(d) != null ? (
                <span className="doc-stale">올린 지 {renew(d)}일 · 갱신 필요</span>
              ) : staleDays(d.type, d.at) != null && (
                <span className="doc-stale" title="공고가 최근 발급분을 요구하는지 확인하세요">
                  올린 지 {staleDays(d.type, d.at)}일 · 발급일 확인
                </span>
              )}
              <button type="button" className="link" onClick={() => remove(d)} disabled={busy} aria-label={`${d.name} 지우기`}>
                지우기
              </button>
            </li>
          ))}
        </ul>
      )}
      {!consented && (
        <label className="muted" style={{ display: "block", marginTop: 10 }}>
          <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} /> 올린 서류를 내 계정(Supabase 비공개 저장소)에
          보관하는 데 동의합니다. 지우면 저장소에서도 지워집니다.
        </label>
      )}
      <div className="row">
        <label className="muted">
          서류 종류{" "}
          <select value={docType} onChange={(e) => setDocType(e.target.value)} disabled={busy}>
            <option value="auto">파일 이름으로 자동</option>
            {DOC_TYPES.map((d) => (
              <option key={d.id} value={d.id}>
                {d.label}
              </option>
            ))}
            <option value="">기타</option>
          </select>
        </label>
        {DOC_CAUTION[docType] && (
          <div className="doc-caution" role="note">
            ⚠ {DOC_CAUTION[docType]}
          </div>
        )}
        <input
          ref={fileRef}
          type="file"
          accept={DOC_ACCEPT}
          disabled={busy || (!consented && !agree)}
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) upload(f);
          }}
        />
        {busy && <span className="muted">처리 중…</span>}
      </div>
      {note && (
        <div className="muted" role="status">
          {note}
        </div>
      )}
    </section>
  );
}
