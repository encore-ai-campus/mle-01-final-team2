"use client";
// SCR-04 신청서 초안(FR-N20·N21, 2026-12-08 사용자 결정, 팀 검토 전).
// 공고 첨부에서 찾은 양식(N-04)을 고르거나, 없으면 사용자가 양식을 올려(D-04) 바로 초안을 만든다.
// 짧은 칸·보기는 규칙이 내 기업 조건으로 채우고 모델은 틀린 것만 고친다(코드가 다시 검사). 서술 칸은 사용자가 쓴 회사 정보를
// 그대로 옮기고, '문장 다듬기'를 누를 때만 모델이 다듬는다. 초안은 서버에 저장하지 않는다(D-01 작업 문서 전).
// 조건·회사 정보로 못 채운 빈칸은 모델이 공고 내용에 맞춘 '예시'로 채운다(EXAMPLE, 2026-12-08 사용자 결정). 예시는 따로 표시하고
// 복사할 때도 [예시]를 붙여, 그대로 제출하지 않게 한다.
// '원본 양식으로 받기'는 화면의 값(예시 칸 포함, 사용자 결정)을 공고 원문 양식 파일에 채운 HWPX를 내려받는다. PDF·DOCX는 표로 다시 만든 HWPX다.
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/auth";
import { matchesExtension, SNIFF_BYTES } from "@/lib/fileMagic";
import { hasPII, loadProfile, toApiProfile, isEmptyProfile } from "@/lib/profile";

type FormInfo = { form_id: string; name: string; file_name: string; document_type: string; format: string; source: string; fields_detected: number };
type FormsResp = { notice_id: string; action: string; required_documents: string[]; forms: FormInfo[]; sign_yourself: string[] };
type UploadedField = { id: string; label: string; kind?: string; required?: boolean; group?: string; section?: string; unit?: string;
  hint?: string; options?: string[]; columns?: string[]; rows?: string[] };
type UploadedForm = FormInfo & { fields: UploadedField[]; required_docs: string[] };
type ParseResp = { status: "PARSED" | "NO_FIELDS" | "FAILED"; forms: UploadedForm[]; required_documents: string[]; message?: string };
type DraftField = { field_id: string; label: string; kind?: string; group?: string; section?: string; options?: string[]; unit?: string;
  hint?: string; required?: boolean; status: "AUTO" | "EXAMPLE" | "BLANK" | "MANUAL"; text: string; note?: string;
  history?: { by: string; action: string; before: string; reason: string }[]; needs_confirm?: boolean; polish?: string };
type Check = { code: string; field_id: string; message: string };
type Draft = { form_id: string; form_name: string; document_type: string; review: { status: string; applied: unknown[]; rejected: unknown[] };
  example?: { status: string; filled: number };
  counts: Record<string, number>; fields: DraftField[]; checks: Check[]; notice: string };

const FORM_EXT = ["hwp", "hwpx", "pdf", "docx"];
const MAX_FORM_BYTES = 4 * 1024 * 1024;
const DOC_TYPE: Record<string, string> = { APPLICATION: "신청서", BUSINESS_PLAN: "사업계획서" };
const STATUS: Record<string, [string, string]> = {
  AUTO: ["채움", "SATISFIED"],
  EXAMPLE: ["예시", "EXAMPLE"],
  BLANK: ["빈칸", "NEEDS_CHECK"],
  MANUAL: ["직접 입력", ""],
};
const FACT_KEYS = ["회사 소개", "주요 제품·서비스", "사업 아이템", "추진 계획"];
// 칸마다 다른 예시(2026-12-15: 모든 칸이 같은 예시라 무엇을 쓰는지 알기 어려웠다)
const FACT_HINT: Record<string, string> = {
  "회사 소개": "예: 2023년에 세운 식품 포장재 회사로, 직원 5명이 생분해 용기를 만듭니다.",
  "주요 제품·서비스": "예: 옥수수 전분으로 만든 배달 용기, 카페용 컵 뚜껑",
  "사업 아이템": "예: 플라스틱 대신 쓸 수 있는 생분해 배달 용기",
  "추진 계획": "예: 내년 상반기 시제품 완성, 하반기 배달앱 입점 업체 10곳에 납품",
};
const POLISH_MSG: Record<string, string> = {
  NOT_ALLOWED: "직접 입력하는 칸은 다듬지 않습니다.",
  NO_INPUT: "다듬을 내용이 없습니다. 칸에 문장을 쓰거나 회사 정보를 채워 주세요.",
  UNAVAILABLE: "지금은 문장 다듬기를 쓸 수 없습니다. 잠시 뒤 다시 시도해 주세요.",
  EMPTY: "다듬은 결과가 비어 있어 원래 문장을 두었습니다.",
};

async function errorText(r: Response): Promise<string> {
  try {
    const j = await r.json();
    const d = j?.detail;
    if (typeof d === "string") return d;
    if (d?.error?.message) return d.error.message;
    if (d?.message) return d.message;
    if (j?.message) return j.message;
  } catch {
    /* 본문이 JSON이 아니면 상태 코드로 알린다 */
  }
  return r.status === 401 ? "로그인이 필요합니다." : r.status === 413 ? "파일이 너무 큽니다(4MB까지)." : r.status === 429 ? "요청이 많습니다. 잠시 뒤 다시 시도해 주세요." : `요청에 실패했습니다(${r.status}).`;
}

/** 올린 양식 → 초안 요청의 form(서버 UploadedForm 한도에 맞춰 자른다) */
function inlineForm(f: UploadedForm) {
  return {
    form_id: f.form_id, name: f.name.slice(0, 200), document_type: f.document_type,
    fields: f.fields.slice(0, 300).map((x) => ({
      id: x.id, label: x.label.slice(0, 120), kind: x.kind, required: x.required, group: x.group?.slice(0, 120),
      section: x.section?.slice(0, 120), unit: x.unit?.slice(0, 20), hint: x.hint?.slice(0, 400),
      options: x.options?.slice(0, 20), columns: x.columns?.slice(0, 20), rows: x.rows?.slice(0, 30),
    })),
  };
}

export default function ApplyDraft({ id }: { id: string }) {
  const [title, setTitle] = useState<string>("");
  const [detailUrl, setDetailUrl] = useState<string | null>(null);
  const [forms, setForms] = useState<FormsResp | null>(null);
  const [formsError, setFormsError] = useState<string | null>(null);
  const [uploaded, setUploaded] = useState<UploadedForm[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [upload, setUpload] = useState<{ busy: boolean; message: string | null; error: boolean }>({ busy: false, message: null, error: false });
  const [facts, setFacts] = useState<{ key: string; value: string }[]>(FACT_KEYS.map((key) => ({ key, value: "" })));
  const [profileNote, setProfileNote] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [polishing, setPolishing] = useState<string | null>(null);
  const [polishMsg, setPolishMsg] = useState<Record<string, string>>({});
  const [copied, setCopied] = useState(false);
  const [needLogin, setNeedLogin] = useState(false);
  const [examples, setExamples] = useState(true);
  const [files, setFiles] = useState<Record<string, File>>({}); // 올린 양식 form_id → 파일(원본 양식으로 받을 때 다시 보낸다)
  const [exporting, setExporting] = useState(false);
  const [exportMsg, setExportMsg] = useState<{ text: string; error: boolean } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const seg = encodeURIComponent(id);

  useEffect(() => {
    apiFetch(`/api/notices/${seg}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d) {
          setTitle(d.title ?? "");
          setDetailUrl(d.detail_url ?? null);
        }
      })
      .catch(() => undefined);
    apiFetch(`/api/notices/${seg}/forms`)
      .then(async (r) => {
        if (r.status === 401) setNeedLogin(true);
        if (!r.ok) throw new Error(await errorText(r));
        const d = (await r.json()) as FormsResp;
        setForms(d);
        if (d.forms.length) setSelected(d.forms[0].form_id);
      })
      .catch((e: Error) => setFormsError(e.message));
    const p = loadProfile();
    if (!p || isEmptyProfile(p)) setProfileNote("내 기업 조건이 비어 있어 회사 규모·업력 같은 칸은 빈칸으로 남습니다. 공고 찾기에서 조건을 넣으면 함께 채웁니다.");
  }, [seg]);

  async function onFile(file: File | undefined) {
    if (!file) return;
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (!FORM_EXT.includes(ext)) return setUpload({ busy: false, message: "HWP·HWPX·PDF·DOCX 파일만 올릴 수 있습니다.", error: true });
    if (file.size > MAX_FORM_BYTES) return setUpload({ busy: false, message: "양식 파일은 4MB까지 올릴 수 있습니다.", error: true });
    const head = new Uint8Array(await file.slice(0, SNIFF_BYTES).arrayBuffer());
    if (!matchesExtension(ext, head)) return setUpload({ busy: false, message: "파일 내용이 확장자와 맞지 않습니다.", error: true });
    setUpload({ busy: true, message: "양식을 읽는 중…", error: false });
    try {
      const r = await apiFetch(`/api/applications/forms/parse?notice_id=${seg}`, {
        method: "POST",
        headers: { "content-type": "application/octet-stream", "x-file-name": encodeURIComponent(file.name) },
        body: await file.arrayBuffer(),
      });
      if (!r.ok) throw new Error(await errorText(r));
      const d = (await r.json()) as ParseResp;
      if (d.status !== "PARSED") return setUpload({ busy: false, message: d.message ?? "양식에서 항목을 찾지 못했습니다.", error: true });
      setUploaded((prev) => [...prev.filter((f) => !d.forms.some((n) => n.form_id === f.form_id)), ...d.forms]);
      setFiles((prev) => ({ ...prev, ...Object.fromEntries(d.forms.map((f) => [f.form_id, file])) }));
      setSelected(d.forms[0].form_id);
      setUpload({ busy: false, message: `양식에서 ${d.forms.map((f) => `${DOC_TYPE[f.document_type]} 항목 ${f.fields_detected}개`).join(", ")}를 찾았습니다. 초안을 만듭니다.`, error: false });
      await makeDraft(d.forms[0].form_id, d.forms);
    } catch (e) {
      setUpload({ busy: false, message: (e as Error).message, error: true });
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  function requestBody(formId: string, extra: UploadedForm[] = []) {
    const up = [...uploaded, ...extra].find((f) => f.form_id === formId);
    const company_facts = Object.fromEntries(facts.filter((f) => f.key.trim() && f.value.trim()).map((f) => [f.key.trim().slice(0, 60), f.value.trim()]));
    const p = loadProfile();
    return {
      notice_id: id,
      ...(up ? { form: inlineForm(up) } : { form_id: formId }),
      profile: p ? toApiProfile(p) : {},
      company_facts,
      examples,
    };
  }

  function factsPII(): boolean {
    if (facts.some((f) => hasPII(f.key) || hasPII(f.value))) {
      setError("회사 정보에 주민등록번호·전화번호·이메일 같은 개인정보는 넣지 마세요. 그런 칸은 직접 입력하는 칸으로 남겨 둡니다.");
      return true;
    }
    return false;
  }

  async function makeDraft(formId = selected, extra: UploadedForm[] = []) {
    if (!formId || factsPII()) return;
    setBusy(true);
    setError(null);
    setPolishMsg({});
    setExportMsg(null);
    try {
      const r = await apiFetch("/api/applications/draft", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(requestBody(formId, extra)),
      });
      if (!r.ok) throw new Error(await errorText(r));
      const d = (await r.json()) as Draft;
      setDraft(d);
      setTexts(Object.fromEntries(d.fields.map((f) => [f.field_id, f.text])));
      setTimeout(() => document.getElementById("draft-result")?.scrollIntoView({ behavior: "smooth", block: "start" }), 0);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function polish(f: DraftField) {
    if (!draft || factsPII()) return;
    setPolishing(f.field_id);
    setPolishMsg((m) => ({ ...m, [f.field_id]: "" }));
    try {
      const r = await apiFetch("/api/applications/draft/polish", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ...requestBody(draft.form_id), field_id: f.field_id, current_text: (texts[f.field_id] ?? "").slice(0, 2000) }),
      });
      if (!r.ok) throw new Error(await errorText(r));
      const d = (await r.json()) as DraftField;
      if (d.polish === "OK") {
        setTexts((t) => ({ ...t, [f.field_id]: d.text }));
        setPolishMsg((m) => ({ ...m, [f.field_id]: "다듬었습니다. 숫자·사실이 맞는지 확인하세요. '[입력 필요]'는 직접 채우세요." }));
      } else {
        setPolishMsg((m) => ({ ...m, [f.field_id]: POLISH_MSG[d.polish ?? ""] ?? "다듬지 못했습니다." }));
      }
    } catch (e) {
      setPolishMsg((m) => ({ ...m, [f.field_id]: (e as Error).message }));
    } finally {
      setPolishing(null);
    }
  }

  async function exportFile() {
    if (!draft) return;
    setExporting(true);
    setExportMsg(null);
    try {
      const values = Object.fromEntries(draft.fields.map((f) => [f.field_id, (texts[f.field_id] ?? "").slice(0, 2000)]).filter(([, v]) => v.trim()));
      const up = uploaded.find((f) => f.form_id === draft.form_id);
      const file = up ? files[draft.form_id] : undefined;
      if (up && !file) throw new Error("올린 양식 파일을 다시 넣어 주세요.");
      const json = new TextEncoder().encode(JSON.stringify({ notice_id: id, ...(up ? { form: inlineForm(up) } : { form_id: draft.form_id }), values }));
      const body = new Uint8Array(json.byteLength + (file ? file.size : 0));
      body.set(json, 0);
      if (file) body.set(new Uint8Array(await file.arrayBuffer()), json.byteLength);
      const headers: Record<string, string> = { "content-type": "application/octet-stream", "x-json-length": String(json.byteLength) };
      if (file) headers["x-file-name"] = encodeURIComponent(file.name);
      const r = await apiFetch("/api/applications/draft/export", { method: "POST", headers, body });
      if (!r.ok) throw new Error(await errorText(r));
      const blob = await r.blob();
      const cd = r.headers.get("content-disposition") ?? "";
      const m = /filename\*=UTF-8''([^;]+)/.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : "신청서_초안.hwpx";
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      let report: { filled: number; rebuilt: boolean; skipped: string[] } = { filled: 0, rebuilt: false, skipped: [] };
      try {
        report = JSON.parse(decodeURIComponent(r.headers.get("x-fill-report") ?? "")) as typeof report;
      } catch {
        /* 보고가 없어도 파일은 받았다 */
      }
      const labelOf = new Map(draft.fields.map((f) => [f.field_id, f.label]));
      const skipped = report.skipped.map((x) => labelOf.get(x) ?? x);
      setExportMsg({
        text: `${name} 파일을 받았습니다. ${report.filled}칸을 채웠습니다.` +
          (report.rebuilt ? " PDF·DOCX 양식이라 표를 다시 만든 한글 파일입니다. 모양이 원본과 다를 수 있으니 원본과 맞춰 보세요." : "") +
          (skipped.length ? ` 직접 옮겨 적을 칸: ${skipped.join(", ")}.` : "") +
          " 보기(□) 칸과 직접 입력 칸은 한글에서 채워 주세요.",
        error: false,
      });
    } catch (e) {
      setExportMsg({ text: (e as Error).message, error: true });
    } finally {
      setExporting(false);
    }
  }

  async function copyAll() {
    if (!draft) return;
    const lines = draft.fields.map((f) => {
      const t = texts[f.field_id] || (f.status === "MANUAL" ? "(직접 입력)" : "");
      const ex = f.status === "EXAMPLE" && t === f.text ? "[예시] " : ""; // 고치지 않은 예시는 표시를 남긴다
      return `${f.group ? `[${f.group}] ` : ""}${f.label}: ${ex}${t}`;
    });
    try {
      await navigator.clipboard.writeText(`${draft.form_name}\n\n${lines.join("\n")}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("복사하지 못했습니다. 칸을 직접 선택해 복사해 주세요.");
    }
  }

  const allForms: FormInfo[] = [...(forms?.forms ?? []), ...uploaded];
  const noAutoForm = forms !== null && forms.forms.length === 0;
  const checksBy = new Map<string, Check[]>();
  for (const c of draft?.checks ?? []) checksBy.set(c.field_id, [...(checksBy.get(c.field_id) ?? []), c]);

  return (
    <main>
      <div className="muted">
        <Link href="/find">← 공고 찾기</Link> · <Link href={`/notices/${seg}`}>공고 상세</Link>
      </div>
      <h1 title={`공고 번호 ${id}`}>신청서 만들기</h1>
      {title && <div className="meta">{title}</div>}
      <div className="banner info">
        참고용 초안입니다. 공고 원문 양식에 옮겨 직접 확인·수정한 뒤 제출하세요. 시스템이 대신 제출하지 않고, 초안과 회사 정보를 저장하지 않습니다.
      </div>
      {needLogin && (
        <div className="banner">
          신청서 초안은 로그인한 뒤 만들 수 있습니다. <Link href="/login">로그인</Link>
        </div>
      )}
      {profileNote && <div className="banner">{profileNote}</div>}

      <section className="panel">
        <h2>1. 양식 고르기</h2>
        {!forms && !formsError && <div className="muted">공고 첨부에서 양식을 찾는 중…</div>}
        {formsError && !needLogin && <div className="errs">양식 목록을 불러오지 못했습니다: {formsError}</div>}
        {noAutoForm && (
          <p className="muted">
            이 공고의 첨부에서 신청서·사업계획서 양식을 찾지 못했습니다{id.startsWith("KSTARTUP") ? "(K-Startup 공고는 첨부를 모으지 않습니다)" : ""}.{" "}
            {detailUrl ? <a href={detailUrl} target="_blank" rel="noreferrer">공고 원문</a> : "공고 원문"}에서 양식을 받아 아래에 넣어 주세요.
          </p>
        )}
        {allForms.length > 0 && (
          <div className="row">
            {allForms.map((f) => (
              <label key={f.form_id} className="check choice">
                <input type="radio" name="form" checked={selected === f.form_id} onChange={() => setSelected(f.form_id)} />
                {DOC_TYPE[f.document_type] ?? f.document_type} · {f.name || f.file_name}
                <span className="muted" style={{ fontWeight: 400 }}>({f.source === "USER_UPLOAD" ? "올린 양식" : "공고 첨부"}, 항목 {f.fields_detected}개)</span>
              </label>
            ))}
          </div>
        )}
        {forms && forms.required_documents.length > 0 && (
          <details style={{ marginTop: 12 }}>
            <summary className="muted">공고가 요구하는 서류 {forms.required_documents.length}개</summary>
            <ul>{forms.required_documents.map((d) => <li key={d}>{d}</li>)}</ul>
          </details>
        )}
        {forms && forms.sign_yourself.length > 0 && (
          <div className="meta">직접 서명할 서류(초안을 만들지 않습니다): {forms.sign_yourself.join(", ")}</div>
        )}

        <div className="panel" style={{ marginTop: 16, borderStyle: "dashed" }}>
          <strong>양식 넣기</strong>
          <div className="muted" style={{ marginTop: 4 }}>
            {noAutoForm ? "공고 원문에서 받은 신청서·사업계획서 파일을 넣으면 바로 초안을 만듭니다." : "다른 양식을 쓰려면 파일을 넣으세요. 바로 초안을 만듭니다."}{" "}
            HWP·HWPX·PDF·DOCX, 4MB까지. 파일은 읽은 뒤 바로 지우고 저장하지 않습니다.
          </div>
          <div className="row">
            {/* 브라우저 기본 파일 칸 대신 단추 모양(2026-12-15). 입력은 그대로 label 안에 있어 키보드로도 고를 수 있다 */}
            <label className={`btn file-pick${upload.busy || busy ? " disabled" : ""}`}>
              <input ref={fileRef} type="file" className="sr-only" accept=".hwp,.hwpx,.pdf,.docx" disabled={upload.busy || busy} onChange={(e) => onFile(e.target.files?.[0])} />
              {upload.busy ? "양식 읽는 중…" : "양식 파일 고르기"}
            </label>
          </div>
          {upload.message && <div className={upload.error ? "errs" : "muted"} style={{ marginTop: 8 }}>{upload.message}</div>}
        </div>
      </section>

      <section className="panel">
        <h2>2. 회사 정보(선택)</h2>
        <p className="muted">
          서술 칸(회사 소개·사업 내용 등)은 여기 쓴 문장만 옮깁니다. 비워 두면 빈칸으로 남고, 쓰지 않은 숫자·실적은 만들지 않습니다. 개인정보는 넣지 마세요.
        </p>
        {facts.map((f, i) => (
          <div key={i} className="row" style={{ alignItems: "flex-start" }}>
            <input value={f.key} maxLength={60} aria-label="항목 이름" style={{ width: 180 }}
              onChange={(e) => setFacts((xs) => xs.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))} />
            <textarea value={f.value} maxLength={2000} aria-label={`${f.key} 내용`} style={{ flex: 1, marginTop: 0 }}
              placeholder={FACT_HINT[f.key] ?? "이 항목에 넣을 내용을 적어 주세요."}
              onChange={(e) => setFacts((xs) => xs.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} />
          </div>
        ))}
        {facts.length < 30 && (
          <div className="row">
            <button type="button" className="btn" onClick={() => setFacts((xs) => [...xs, { key: "", value: "" }])}>항목 추가</button>
          </div>
        )}
      </section>

      <label className="check" style={{ marginTop: 12 }}>
        <input type="checkbox" checked={examples} onChange={(e) => setExamples(e.target.checked)} />
        조건·회사 정보로 못 채운 칸은 AI가 공고에 맞춘 예시로 채우기
      </label>
      <div className="row">
        <button type="button" className="btn primary" disabled={!selected || busy || upload.busy} onClick={() => makeDraft()}>
          {busy ? "초안 만드는 중…" : draft ? "초안 다시 만들기" : "초안 만들기"}
        </button>
        {!selected && forms && <span className="muted">양식을 고르거나 넣어 주세요.</span>}
      </div>
      {error && <div className="errs" style={{ marginTop: 8 }}>{error}</div>}

      {draft && (
        <section className="panel" id="draft-result">
          <div className="card-head">
            <h2>{DOC_TYPE[draft.document_type] ?? ""} 초안 · {draft.form_name}</h2>
            <span className="row" style={{ marginTop: 0 }}>
              <span className="badge SATISFIED">채움 {draft.counts.AUTO ?? 0}</span>
              {(draft.counts.EXAMPLE ?? 0) > 0 && <span className="badge EXAMPLE">예시 {draft.counts.EXAMPLE}</span>}
              <span className="badge NEEDS_CHECK">빈칸 {draft.counts.BLANK ?? 0}</span>
              <span className="badge">직접 입력 {draft.counts.MANUAL ?? 0}</span>
              <button type="button" className="btn primary" disabled={exporting} onClick={exportFile}>
                {exporting ? "양식에 채우는 중…" : "원본 양식으로 받기(HWPX)"}
              </button>
              <button type="button" className="btn" onClick={copyAll}>{copied ? "복사했습니다" : "전체 복사"}</button>
            </span>
          </div>
          <div className="meta">
            {draft.review.status === "OK"
              ? `검토 모델이 ${draft.review.applied.length}곳을 고쳤습니다${draft.review.rejected.length ? `(근거 없는 수정 ${draft.review.rejected.length}건은 버렸습니다)` : ""}.`
              : "검토 모델을 쓰지 못해 규칙으로 채운 결과만 보여 줍니다."}
          </div>
          {(draft.counts.EXAMPLE ?? 0) > 0 && (
            <div className="banner info">
              <strong>예시</strong> 칸 {draft.counts.EXAMPLE}개는 조건·회사 정보가 없어 AI가 공고 내용에 맞춰 쓴 작성 예시입니다. 사실이 아니니 우리 회사
              내용으로 바꿔 쓰세요. &lsquo;○○&rsquo;은 직접 채울 곳입니다. 회사 정보를 넣고 다시 만들면 그 내용이 먼저 들어갑니다.
            </div>
          )}
          {exportMsg && <div className={exportMsg.error ? "errs" : "banner info"} style={{ marginTop: 8 }}>{exportMsg.text}</div>}
          {draft.example?.status === "UNAVAILABLE" && <div className="meta">지금은 예시를 만들지 못해 빈칸으로 두었습니다.</div>}
          {draft.checks.length > 0 && (
            <div className="banner">
              확인할 곳 {draft.checks.length}개: {draft.checks.map((c) => c.message).slice(0, 5).join(" · ")}
              {draft.checks.length > 5 ? " …" : ""}
            </div>
          )}
          {draft.fields.map((f, i) => {
            const prev = draft.fields[i - 1];
            const head = f.section && f.section !== prev?.section ? f.section : null;
            const [label, cls] = STATUS[f.status];
            const narrative = f.kind === "narrative";
            return (
              <div key={f.field_id}>
                {head && <h3 style={{ marginTop: 20 }}>{head}</h3>}
                <div style={{ marginTop: 14 }}>
                  <div className="row" style={{ marginTop: 0 }}>
                    <strong>{f.group ? `${f.group} · ` : ""}{f.label}{f.unit ? ` (${f.unit})` : ""}</strong>
                    {f.required && <span className="ex-badge">필수</span>}
                    <span className={`badge ${cls}`}>{label}</span>
                    {f.history?.length ? <span className="muted" title={f.history.map((h) => h.reason).join(" / ")}>검토가 고침</span> : null}
                  </div>
                  {f.status === "MANUAL" ? (
                    <div className="muted" style={{ marginTop: 6 }}>{f.note ?? "직접 입력하세요"}</div>
                  ) : narrative ? (
                    <textarea value={texts[f.field_id] ?? ""} rows={4} maxLength={2000} aria-label={f.label}
                      onChange={(e) => setTexts((t) => ({ ...t, [f.field_id]: e.target.value }))} />
                  ) : (
                    <input value={texts[f.field_id] ?? ""} aria-label={f.label} style={{ width: "100%", marginTop: 6 }}
                      onChange={(e) => setTexts((t) => ({ ...t, [f.field_id]: e.target.value }))} />
                  )}
                  {f.options?.length ? <div className="meta">보기: {f.options.join(" / ")}</div> : null}
                  {f.status !== "MANUAL" && f.note && <div className="meta">{f.note}</div>}
                  {checksBy.get(f.field_id)?.map((c) => <div key={c.code} className="errs">{c.message}</div>)}
                  {narrative && f.status !== "MANUAL" && (
                    <div className="row" style={{ marginTop: 6 }}>
                      <button type="button" className="btn" disabled={polishing !== null} onClick={() => polish(f)}>
                        {polishing === f.field_id ? "다듬는 중…" : "문장 다듬기"}
                      </button>
                      {polishMsg[f.field_id] && <span className="muted">{polishMsg[f.field_id]}</span>}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
          <div className="banner info" style={{ marginTop: 20 }}>{draft.notice}</div>
        </section>
      )}
    </main>
  );
}
