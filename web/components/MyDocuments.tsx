"use client";
// 마이페이지 '필수 서류' 보관함(2026-12-03 사용자 결정, 팀 검토 전).
// 브라우저가 로그인 토큰으로 Supabase Storage 비공개 버킷(user-documents)에 직접 올리고 받는다. API 서버를 거치지 않는다.
// 자기 폴더(<사용자 ID>/)만 보고 지울 수 있고, 올리기는 서류 저장 동의(consents.store_documents)가 있어야 한다(RLS,
// supabase/migrations/20261203200000_user_documents.sql). 원래 파일 이름·서류 종류는 경로에 넣어 새 표 없이 보여 준다(lib/documents.ts).
// 서류 종류는 공고 상세의 '제출 서류 확인' 카드가 보관함과 맞춰 볼 때 쓴다.
import { useCallback, useEffect, useRef, useState } from "react";

import { supabase, useAuth } from "@/lib/auth";
import { BUCKET, DOC_CAUTION, DOC_LABEL, DOC_TYPES, docKey, guessDocType, listDocs, staleDays, type StoredDoc } from "@/lib/documents";
import { MAX_DOC_BYTES, matchesExtension, SNIFF_BYTES } from "@/lib/fileMagic";
import { day } from "@/lib/labels";

const MAX_BYTES = MAX_DOC_BYTES; // 버킷 file_size_limit(10MB)과 같게
const MAX_FILES = 30;
const TYPES: Record<string, string> = {
  pdf: "application/pdf",
  hwp: "application/x-hwp",
  hwpx: "application/hwp+zip",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
};
const ACCEPT = Object.keys(TYPES).map((e) => `.${e}`).join(",");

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
    const sb = await supabase();
    if (!sb || !uid) return;
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (!TYPES[ext]) return setNote("PDF·HWP·HWPX·DOCX·JPG·PNG 파일만 올릴 수 있습니다.");
    if (file.size > MAX_BYTES) return setNote("10MB보다 큰 파일은 올릴 수 없습니다.");
    if ((docs?.length ?? 0) >= MAX_FILES) return setNote(`서류는 ${MAX_FILES}개까지 보관할 수 있습니다. 안 쓰는 서류를 지운 뒤 올려 주세요.`);
    if (!consented && !agree) return setNote("먼저 서류 보관 동의에 체크해 주세요.");
    setBusy(true);
    setNote("");
    try {
      // 확장자만 바꾼 파일은 올리지 않는다: 파일 앞부분(매직 바이트)이 확장자 형식과 맞아야 한다(lib/fileMagic.ts)
      const head = new Uint8Array(await file.slice(0, SNIFF_BYTES).arrayBuffer().catch(() => new ArrayBuffer(0)));
      if (!matchesExtension(ext, head)) {
        setNote(`파일 내용이 ${ext.toUpperCase()} 형식이 아닙니다. 확장자를 바꾼 파일이거나 손상된 파일일 수 있습니다. 원본 파일을 올려 주세요.`);
        return;
      }
      if (!consented) {
        const c = await sb.from("consents").upsert({ user_id: uid, store_documents: true }, { onConflict: "user_id" });
        if (c.error) throw c.error;
        setConsented(true);
      }
      const name = file.name.slice(0, 80);
      const type = docType === "auto" ? guessDocType(name) : docType;
      const up = await sb.storage.from(BUCKET).upload(`${uid}/${docKey(name, type)}`, file, { contentType: TYPES[ext], upsert: false });
      if (up.error) throw up.error;
      setNote(`'${name}'을(를) ${type ? `${DOC_LABEL[type]}(으)로` : "기타 서류로"} 올렸습니다.${type && DOC_CAUTION[type] ? ` ${DOC_CAUTION[type]}` : ""}`);
      await load();
    } catch {
      setNote("서류를 올리지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function download(d: Doc) {
    const sb = await supabase();
    if (!sb) return;
    const { data, error } = await sb.storage.from(BUCKET).createSignedUrl(d.path, 60, { download: d.name });
    if (error || !data) return setNote("내려받기 주소를 만들지 못했습니다.");
    window.location.href = data.signedUrl;
  }

  async function remove(d: Doc) {
    const sb = await supabase();
    if (!sb) return;
    setBusy(true);
    const { error } = await sb.storage.from(BUCKET).remove([d.path]);
    setBusy(false);
    if (error) return setNote("서류를 지우지 못했습니다.");
    setNote(`'${d.name}'을(를) 지웠습니다.`);
    await load();
  }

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
              {staleDays(d.type, d.at) != null && (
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
          accept={ACCEPT}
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
