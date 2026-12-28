"use client";
// SCR-04 신청서 초안(FR-N20·N21, 2026-12-08 사용자 결정, 팀 검토 전). 2026-12-16 양식 중심으로 다시 짬(사용자 결정).
// 파일을 고르면(공고 첨부 N-04 또는 사용자가 올린 양식 D-04) 그 파일 안의 신청서·사업계획서를 한 페이지에 서식별로 보여 준다.
// - 내 기업 조건으로 채울 수 있는 칸(직원 수·매출·설립일·업력·업종·기업 규모)은 규칙이 자동으로 채운다(모델은 틀린 것만 고친다).
// - 기업명·대표자·연락처 같은 회사 기본 정보는 이 브라우저에만 기억해 다른 서식·공고의 같은 칸에 넣는다(서버에 저장하지 않는다).
// - 나머지 칸은 사용자가 직접 쓰고, 칸마다 [AI 예시로 채우기](공고에 맞춘 작성 예시, EXAMPLE)와 서술 칸의 [문장 다듬기]를 둔다.
//   모델은 사용자가 누른 칸 하나만 본다. 기업명·대표자·연락처 같은 직접 입력 칸은 모델에 보내지 않는다.
// - 원본 양식(HWPX)에 들어가는 칸만 본문에 두고, 들어가지 않는 칸은 아래 '받은 파일에서 직접 채울 곳'에 모은다(fill-preview).
// '원본 양식으로 받기'는 같은 파일의 모든 서식 값을 한 파일에 채운 HWPX를 내려받는다. 보기(□)는 고른 보기를 ■로 바꾼다.
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { caughtMessage } from "@/lib/labels";
import ErrorBanner from "@/components/ErrorBanner";
import OwnModelSwitch from "@/components/OwnModelSwitch";
import { apiFetch } from "@/lib/auth";
import { matchesExtension, SNIFF_BYTES } from "@/lib/fileMagic";
import { OWN_MODEL_ON_NOTE, ownModelOnly } from "@/lib/ownModel";
import { loadProfile, toApiProfile, isEmptyProfile } from "@/lib/profile";

type FormInfo = { form_id: string; name: string; file_name: string; document_type: string; format: string; source: string; fields_detected: number };
type FormsResp = { notice_id: string; action: string; required_documents: string[]; forms: FormInfo[]; sign_yourself: string[] };
type UploadedField = { id: string; label: string; kind?: string; required?: boolean; group?: string; section?: string; unit?: string;
  hint?: string; options?: string[]; columns?: string[]; rows?: string[] };
type UploadedForm = FormInfo & { fields: UploadedField[]; required_docs: string[] };
type ParseResp = { status: "PARSED" | "NO_FIELDS" | "FAILED"; forms: UploadedForm[]; required_documents: string[]; message?: string };
type DraftField = { field_id: string; label: string; kind?: string; group?: string; section?: string; options?: string[]; unit?: string;
  hint?: string; required?: boolean; columns?: string[]; rows?: string[]; status: "AUTO" | "EXAMPLE" | "BLANK" | "MANUAL"; text: string; note?: string; extra?: boolean;
  display?: string; // 모델 칸 정리(form_fields_llm)가 준 화면 이름. label은 원본 양식에 채울 때 쓰는 글자
  history?: { by: string; action: string; before: string; reason: string }[]; needs_confirm?: boolean; polish?: string; example?: string; can_example?: boolean };
type Check = { code: string; field_id: string; message: string };
type Draft = { form_id: string; form_name: string; document_type: string; review: { status: string; applied: unknown[]; rejected: unknown[] };
  counts: Record<string, number>; fields: DraftField[]; checks: Check[]; notice: string };
type ExtraField = UploadedField & { after?: string | null; can_example?: boolean };
/** 원본 양식에서 찾은 표: 머리글(columns), 행 이름(rows, 없으면 빈 행에 차례로), 쓸 수 있는 행 수, 쓰지 않는 열(연번 등) */
type TableShape = { columns: string[]; rows: string[] | null; capacity: number; skip: number[] };
type Preview = { fillable: string[]; skipped: { field_id: string; label: string; reason: string }[]; rebuilt: boolean;
  extra_fields?: ExtraField[]; tickable?: string[]; tables?: Record<string, TableShape> };
/** 서식 하나의 화면 상태 */
type Sheet = { draft: Draft | null; preview: Preview | null; extras: ExtraField[]; error: string | null; previewNote: string | null };

const FORM_EXT = ["hwp", "hwpx", "pdf", "docx"];
const MAX_FORM_BYTES = 4 * 1024 * 1024;
const DOC_TYPE: Record<string, string> = { APPLICATION: "신청서", BUSINESS_PLAN: "사업계획서" };
const STATUS: Record<string, [string, string]> = {
  AUTO: ["조건으로 채움", "SATISFIED"],
  EXAMPLE: ["AI 예시", "EXAMPLE"],
  BLANK: ["", ""],
  MANUAL: ["", ""],
};
const POLISH_MSG: Record<string, string> = {
  NOT_ALLOWED: "직접 입력하는 칸은 다듬지 않습니다.",
  NO_INPUT: "다듬을 내용이 없습니다. 칸에 문장을 먼저 써 주세요.",
  UNAVAILABLE: "지금은 문장 다듬기를 쓸 수 없습니다. 잠시 뒤 다시 시도해 주세요.",
  EMPTY: "다듬은 결과가 비어 있어 원래 문장을 두었습니다.",
};
const EXAMPLE_MSG: Record<string, string> = {
  NOT_ALLOWED: "이 칸은 AI 예시를 쓰지 않습니다.",
  EMPTY: "AI가 이 칸의 예시를 만들지 못했습니다. 다시 눌러 보거나 직접 써 주세요.",
  UNAVAILABLE: "지금은 AI 예시를 쓸 수 없습니다. 잠시 뒤 다시 시도해 주세요.",
};
/** 모델을 못 쓴 까닭이 '우리 모델만 쓰기'일 수 있으면 함께 알린다 */
const withOwnNote = (code: string | undefined, msg: string) => (code === "UNAVAILABLE" && ownModelOnly() ? OWN_MODEL_ON_NOTE : msg);
const EXAMPLE_OK = "AI가 공고에 맞춰 쓴 예시입니다. 우리 회사 내용으로 바꿔 쓰고, '○○'는 직접 채우세요.";

// ── 작성 중인 내용 임시 저장(2026-12-16 사용자 결정): 이 브라우저에만, 공고·파일마다, 30일 ──
const DRAFT_PREFIX = "jiwongak.draft.v1:";
const DRAFT_DAYS = 30;
const DRAFT_KEEP = 20; // 저장해 두는 초안 수(오래된 것부터 지운다)
type SavedDraft = { saved_at: number; texts: Record<string, string> };

function draftKey(noticeId: string, file: string) {
  return `${DRAFT_PREFIX}${noticeId}|${file}`;
}

function loadDraft(key: string): SavedDraft | null {
  try {
    const d = JSON.parse(localStorage.getItem(key) ?? "null") as SavedDraft | null;
    if (!d || Date.now() - d.saved_at > DRAFT_DAYS * 86_400_000) return null;
    return d;
  } catch {
    return null;
  }
}

function saveDraft(key: string, texts: Record<string, string>) {
  try {
    if (!Object.keys(texts).length) {
      localStorage.removeItem(key);
      return;
    }
    localStorage.setItem(key, JSON.stringify({ saved_at: Date.now(), texts }));
    const all = Object.keys(localStorage).filter((k) => k.startsWith(DRAFT_PREFIX))
      .map((k) => [k, (JSON.parse(localStorage.getItem(k) ?? "{}") as SavedDraft).saved_at ?? 0] as const)
      .sort((a, b) => b[1] - a[1]);
    for (const [k, at] of all.slice(DRAFT_KEEP)) if (k !== key || !at) localStorage.removeItem(k);
  } catch {
    /* 저장소가 가득 찼거나 못 쓰면 저장하지 않는다 */
  }
}

// ── 표 칸: 값은 JSON [[칸, ...], ...](열 순서). 행 이름 표는 첫 칸이 행 이름 ──
function tableValue(text: string, shape: TableShape): string[][] {
  let rows: string[][] = [];
  try {
    const d = JSON.parse(text || "[]");
    if (Array.isArray(d)) rows = d.filter(Array.isArray).map((r: unknown[]) => r.map((c) => String(c ?? "")));
  } catch {
    rows = [];
  }
  const width = shape.columns.length;
  const pad = (r: string[]) => [...r, ...Array(Math.max(0, width - r.length)).fill("")].slice(0, width);
  if (shape.rows) return shape.rows.map((name) => pad([name, ...(rows.find((r) => r[0] === name)?.slice(1) ?? [])]));
  return (rows.length ? rows : [[]]).map(pad);
}

function tableFilled(text: string, shape: TableShape): boolean {
  return tableValue(text, shape).some((r) => r.some((c, j) => !(shape.rows && j === 0) && !shape.skip.includes(j) && c.trim()));
}

// ── 회사 기본 정보 기억(2026-12-16 사용자 결정): 이 브라우저(localStorage)에만 둔다 ──
const MEMORY_KEY = "jiwongak.company.v1";
const MEMORY_KEYS: [string, RegExp][] = [
  ["name", /^(?:기업|업체|회사|법인|신청기업|기업체)명$|^상호(?:명칭)?$|^상호명$/],
  ["ceo", /^대표자(?:명|성명)?$/],
  ["bizno", /^사업자등록번호$/],
  ["corpno", /^법인등록번호$/],
  ["addr", /^(?:소재지|본사|본사주소|사업장주소|사업장소재지|주소)$/],
  ["tel", /^(?:전화|전화번호|대표전화|연락처)$/],
  ["mobile", /^(?:핸드폰|핸드폰번호|휴대폰|휴대폰번호|휴대전화)$/],
  ["email", /^(?:e-?mail|이메일|전자우편)$/i],
  ["fax", /^(?:fax|팩스|팩스번호)$/i],
  ["homepage", /^(?:홈페이지|웹사이트)$/],
  ["opened", /^(?:설립일|설립일자|사업시작일|개업일|개업연월일|창업일)$/],
  ["industry", /^업종$/],
];

function memoryKey(label: string): string | null {
  const s = label.replace(/[①-⑳*※\s]/g, "").replace(/\(.*?\)|（.*?）/g, "");
  return MEMORY_KEYS.find(([, re]) => re.test(s))?.[0] ?? null;
}

function loadMemory(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(MEMORY_KEY) ?? "{}") as Record<string, string>;
  } catch {
    return {};
  }
}

function saveMemory(k: string, v: string) {
  try {
    const m = loadMemory();
    if (v.trim()) m[k] = v.slice(0, 300);
    else delete m[k];
    localStorage.setItem(MEMORY_KEY, JSON.stringify(m));
  } catch {
    /* 저장소를 못 쓰면 기억하지 않는다 */
  }
}

/** '기 업 명' → '기업명', '자 금 사용계획' → '자금 사용계획': 한 글자씩 띄운 부분만 붙인다 */
function dispLabel(label: string): string {
  const toks = label.trim().split(/\s+/);
  const out: string[] = [];
  let run = "";
  for (const t of toks) { // 이어진 한 글자 한글만 붙인다('기업 및 제품'의 '및'은 그대로)
    if (t.length === 1 && /[가-힣]/.test(t)) run += t;
    else {
      if (run) out.push(run);
      run = "";
      out.push(t);
    }
  }
  if (run) out.push(run);
  return out.join(" ");
}

async function errorText(r: Response): Promise<string> {
  try {
    const j = await r.json();
    const d = j?.detail;
    if (typeof d === "string") return d;
    if (d?.error?.message) return d.error.message;
    if (d?.message) return d.message;
    if (j?.error?.message) return j.error.message;
    if (j?.message) return j.message;
  } catch {
    /* 본문이 JSON이 아니면 상태 코드로 알린다 */
  }
  return r.status === 401 ? "로그인이 필요합니다." : r.status === 413 ? "파일이 너무 큽니다(4MB까지)." : r.status === 429 ? "요청이 많습니다. 잠시 뒤 다시 시도해 주세요." : `요청에 실패했습니다(${r.status}).`;
}

/** 더한 칸을 API 항목 모양으로(화면용 after·can_example은 빼고) */
function toUploaded(e: ExtraField): UploadedField {
  return { id: e.id, label: e.label.slice(0, 120), kind: e.kind ?? "short" };
}

/** 올린 양식 → 요청의 form(서버 UploadedForm 한도에 맞춰 자른다) */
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

const isChoice = (f: DraftField) => f.kind !== "table" && !!f.options?.length;
/** 글로 쓰는 칸(보기·표가 아닌 칸) */
const writable = (f: DraftField) => f.kind !== "table" && !f.options?.length;
/** 같은 파일에서 나온 서식 묶음 */
const fileKey = (f: FormInfo) => `${f.source}:${f.file_name}`;
const EMPTY_SHEET: Sheet = { draft: null, preview: null, extras: [], error: null, previewNote: null };

/** 초안 칸 + 원본 양식에서 더 찾은 칸(바로 앞 항목 뒤에 끼워 넣고, 그 항목의 묶음을 따른다) */
function withExtras(fields: DraftField[], extras: ExtraField[]): DraftField[] {
  if (!extras.length) return fields;
  const edited = new Map(fields.filter((f) => f.extra).map((f) => [f.field_id, f])); // AI 예시를 넣은 더한 칸
  const out = fields.filter((f) => !f.extra);
  for (const e of extras) {
    const at = e.after ? out.findIndex((f) => f.field_id === e.after) : -1;
    const base = at >= 0 ? out[at] : out[0];
    const add: DraftField = { field_id: e.id, label: e.label, kind: e.kind ?? "short", status: "BLANK", text: "", can_example: e.can_example,
      group: base?.group, section: base?.section, ...edited.get(e.id), extra: true };
    let i = at + 1; // 같은 항목 뒤에 여러 칸이 붙으면 앞서 넣은 칸 뒤로
    while (i < out.length && out[i].extra) i++;
    out.splice(at >= 0 ? i : 0, 0, add);
  }
  return out;
}

export default function ApplyDraft({ id }: { id: string }) {
  const [title, setTitle] = useState<string>("");
  const [detailUrl, setDetailUrl] = useState<string | null>(null);
  const [forms, setForms] = useState<FormsResp | null>(null);
  const [formsError, setFormsError] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  const [uploaded, setUploaded] = useState<UploadedForm[]>([]);
  const [selected, setSelected] = useState<string>(""); // 고른 파일(fileKey)
  const [upload, setUpload] = useState<{ busy: boolean; message: string | null; error: boolean }>({ busy: false, message: null, error: false });
  const [profileNote, setProfileNote] = useState<string | null>(null);
  const [sheets, setSheets] = useState<Record<string, Sheet>>({}); // form_id → 서식 상태
  const [texts, setTexts] = useState<Record<string, string>>({}); // field_id → 글(같은 파일 안에서 id가 겹치지 않는다)
  const [fromMemory, setFromMemory] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState<string | null>(null); // AI 예시·다듬기 중인 칸
  const [bulk, setBulk] = useState<{ done: number; total: number } | null>(null);
  const [fieldMsg, setFieldMsg] = useState<Record<string, string>>({});
  const [copied, setCopied] = useState(false);
  const [needLogin, setNeedLogin] = useState(false);
  const [files, setFiles] = useState<Record<string, File>>({}); // 올린 양식 form_id → 파일(미리 보기·원본 양식으로 받을 때 다시 보낸다)
  const [exporting, setExporting] = useState(false);
  const [exportMsg, setExportMsg] = useState<{ text: string; error: boolean } | null>(null);
  const [memoryCount, setMemoryCount] = useState(0);
  const [restored, setRestored] = useState<string | null>(null); // 불러온 임시 저장 시각
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [ready, setReady] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const loadedNow = useRef(false); // 방금 불러온 글은 저장하지 않는다(불러온 시각 안내를 남긴다)
  const seg = encodeURIComponent(id);

  const allForms: FormInfo[] = [...(forms?.forms ?? []), ...uploaded];
  const group = allForms.filter((f) => fileKey(f) === selected);
  const groupIds = group.map((f) => f.form_id).join("|");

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
        if (d.forms.length) setSelected(fileKey(d.forms[0]));
      })
      .catch((e) => setFormsError(caughtMessage(e)));
    const p = loadProfile();
    if (!p || isEmptyProfile(p)) setProfileNote("내 기업 조건이 비어 있어 회사 규모·업력 같은 칸도 직접 써야 합니다. 공고 찾기에서 조건을 넣으면 자동으로 채웁니다.");
    setMemoryCount(Object.keys(loadMemory()).length);
  }, [seg, tries]);

  // 파일을 고르면(올린 양식 포함) 그 파일의 서식을 모두 채워 보여 준다
  useEffect(() => {
    if (group.length) void loadGroup(group.map((f) => f.form_id));
  }, [groupIds]); // loadGroup은 매 렌더 새로 만들어지므로 의존성에 넣지 않는다(고른 파일이 바뀔 때만 다시 채운다)

  // 쓰는 대로 이 브라우저에 임시 저장한다(0.6초 뒤). 직접 입력 칸(MANUAL: 주민번호 등)은 저장하지 않는다
  useEffect(() => {
    if (!ready || !selected) return;
    if (loadedNow.current) {
      loadedNow.current = false;
      return;
    }
    const timer = setTimeout(() => {
      const keep: Record<string, string> = {};
      for (const f of allFields()) {
        const v = texts[f.field_id] ?? "";
        if (v.trim() && f.status !== "MANUAL" && !(f.status === "AUTO" && v === f.text)) keep[f.field_id] = v.slice(0, 8000); // 조건으로 자동 채운 그대로인 글은 다시 만들 수 있어 뺀다
      }
      saveDraft(draftKey(id, selected), keep);
      if (Object.keys(keep).length) setSavedAt(Date.now());
    }, 600);
    return () => clearTimeout(timer);
  }, [texts, ready]); // eslint-disable-line react-hooks/exhaustive-deps

  function startOver() {
    try {
      localStorage.removeItem(draftKey(id, selected));
    } catch {
      /* 무시 */
    }
    setTexts({});
    void loadGroup(group.map((f) => f.form_id), true);
  }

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
      setUploaded((prev) => [...prev.filter((f) => fileKey(f) !== fileKey(d.forms[0])), ...d.forms]);
      setFiles((prev) => ({ ...prev, ...Object.fromEntries(d.forms.map((f) => [f.form_id, file])) }));
      setSelected(fileKey(d.forms[0])); // 고른 파일이 바뀌면 위 effect가 칸을 채운다
      setUpload({ busy: false, message: `양식에서 ${d.forms.map((f) => `${DOC_TYPE[f.document_type]} 항목 ${f.fields_detected}개`).join(", ")}를 찾았습니다.`, error: false });
    } catch (e) {
      setUpload({ busy: false, message: caughtMessage(e), error: true });
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  function patchSheet(formId: string, patch: Partial<Sheet>) {
    setSheets((s) => ({ ...s, [formId]: { ...(s[formId] ?? EMPTY_SHEET), ...patch } }));
  }

  function requestBody(formId: string, extras: ExtraField[] = sheets[formId]?.extras ?? []) {
    const up = uploaded.find((f) => f.form_id === formId);
    const p = loadProfile();
    return {
      notice_id: id,
      ...(up ? { form: inlineForm(up) } : { form_id: formId }),
      profile: p ? toApiProfile(p) : {},
      company_facts: {},
      own_model_only: ownModelOnly(),
      examples: false, // 예시는 칸마다 사용자가 누를 때만 쓴다(2026-12-16)
      ...(extras.length ? { extra_fields: extras.map(toUploaded) } : {}),
    };
  }

  /** export·fill-preview 본문: JSON(x-json-length 바이트) + 올린 양식이면 그 파일. formIds[0]이 기준, 나머지는 같은 파일의 다른 서식 */
  async function formBody(formIds: string[], values?: Record<string, string>, extras: ExtraField[] = []) {
    const [first, ...more] = formIds;
    const up = uploaded.find((f) => f.form_id === first);
    const file = up ? files[first] : undefined;
    if (up && !file) throw new Error("올린 양식 파일을 다시 넣어 주세요.");
    const moreUp = more.map((m) => uploaded.find((f) => f.form_id === m)).filter((f): f is UploadedForm => !!f);
    const payload = {
      notice_id: id,
      ...(up ? { form: inlineForm(up), ...(moreUp.length ? { more_forms: moreUp.map(inlineForm) } : {}) }
        : { form_id: first, ...(more.length ? { more_form_ids: more } : {}) }),
      ...(values ? { values } : {}),
      ...(values && extras.length ? { extra_fields: extras.map(toUploaded) } : {}),
    };
    const json = new TextEncoder().encode(JSON.stringify(payload));
    const body = new Uint8Array(json.byteLength + (file ? file.size : 0));
    body.set(json, 0);
    if (file) body.set(new Uint8Array(await file.arrayBuffer()), json.byteLength);
    const headers: Record<string, string> = { "content-type": "application/octet-stream", "x-json-length": String(json.byteLength) };
    if (file) headers["x-file-name"] = encodeURIComponent(file.name);
    return { body, headers };
  }

  async function loadGroup(formIds: string[], fresh = false) {
    setReady(false); // 다 불러오기 전에는 임시 저장하지 않는다(빈 글로 덮어쓰지 않게)
    setBusy(true);
    setError(null);
    setFieldMsg({});
    setExportMsg(null);
    const next: Record<string, Sheet> = {};
    const filled: Record<string, string> = {};
    // 서식마다 동시에 불러온다(한 파일에 서식은 보통 2~3개, 초안은 검토 모델 때문에 하나에 10초 넘게 걸린다)
    await Promise.all(formIds.map(async (formId) => {
      const sheet: Sheet = { ...EMPTY_SHEET };
      try {
        const r = await apiFetch("/api/applications/draft", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ...requestBody(formId, []), review: false }), // 처음엔 규칙 결과만(검토 모델은 서식마다 10초 넘게 걸린다)
        });
        if (!r.ok) throw new Error(await errorText(r));
        sheet.draft = (await r.json()) as Draft;
        for (const f of sheet.draft.fields) filled[f.field_id] = f.text;
      } catch (e) {
        sheet.error = caughtMessage(e);
      }
      if (sheet.draft) {
        try {
          const { body, headers } = await formBody([formId]);
          const r = await apiFetch("/api/applications/draft/fill-preview", { method: "POST", headers, body });
          if (!r.ok) throw new Error(await errorText(r));
          sheet.preview = (await r.json()) as Preview;
          sheet.extras = sheet.preview.extra_fields ?? [];
        } catch (e) {
          sheet.previewNote = `원본 양식에 들어갈 칸을 미리 보지 못했습니다: ${caughtMessage(e)}`;
        }
      }
      next[formId] = sheet;
      setSheets((s) => ({ ...s, [formId]: sheet }));
    }));
    // 이 파일을 전에 쓰다 말았으면 그 글을 먼저 쓰고(임시 저장), 빈 칸은 자동 채움 → 기억한 회사 정보 순으로 채운다
    const memory = loadMemory();
    const saved = fresh ? null : loadDraft(draftKey(id, selected));
    const mem: Record<string, boolean> = {};
    const out: Record<string, string> = {};
    for (const formId of formIds) {
      const s = next[formId];
      if (!s?.draft) continue;
      for (const f of withExtras(s.draft.fields, s.extras)) {
        const kept = saved?.texts[f.field_id]?.trim() ? saved.texts[f.field_id] : filled[f.field_id] ?? "";
        const k = writable(f) ? memoryKey(f.label) : null;
        if (!kept.trim() && k && memory[k]) {
          out[f.field_id] = memory[k];
          mem[f.field_id] = true;
        } else out[f.field_id] = kept;
      }
    }
    setTexts(out);
    setRestored(saved ? new Date(saved.saved_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : null);
    setSavedAt(null);
    setFromMemory(mem);
    setBusy(false);
    loadedNow.current = true;
    setReady(true);
  }

  function allFields(): DraftField[] {
    return group.flatMap((g) => {
      const s = sheets[g.form_id];
      return s?.draft ? withExtras(s.draft.fields, s.extras) : [];
    });
  }

  function onType(f: DraftField, value: string) {
    const k = writable(f) ? memoryKey(f.label) : null;
    setTexts((t) => {
      const out = { ...t, [f.field_id]: value };
      if (k) { // 같은 회사 정보 칸(다른 서식의 기업명 등)이 비어 있거나 같은 값이었으면 함께 바꾼다
        for (const o of allFields()) {
          if (o.field_id !== f.field_id && writable(o) && memoryKey(o.label) === k && (!(t[o.field_id] ?? "").trim() || t[o.field_id] === t[f.field_id])) {
            out[o.field_id] = value;
          }
        }
      }
      return out;
    });
    if (k) {
      saveMemory(k, value);
      setMemoryCount(Object.keys(loadMemory()).length);
    }
    setFromMemory((m) => (m[f.field_id] ? { ...m, [f.field_id]: false } : m));
    setFieldMsg((m) => (m[f.field_id] ? { ...m, [f.field_id]: "" } : m)); // 직접 쓰기 시작하면 지난 안내(예시 실패 등)를 지운다
  }

  function shapeOf(formId: string, fieldId: string): TableShape | undefined {
    return sheets[formId]?.preview?.tables?.[fieldId];
  }

  function setTable(f: DraftField, rows: string[][]) {
    setTexts((t) => ({ ...t, [f.field_id]: JSON.stringify(rows) }));
  }

  function forgetMemory() {
    try {
      localStorage.removeItem(MEMORY_KEY);
    } catch {
      /* 무시 */
    }
    setMemoryCount(0);
    setFromMemory({});
  }

  function toggleOption(f: DraftField, option: string, on: boolean) {
    setTexts((t) => {
      const cur = (t[f.field_id] ?? "").split("\n").filter(Boolean);
      const next = on ? [...cur.filter((x) => x !== option), option] : cur.filter((x) => x !== option);
      return { ...t, [f.field_id]: (f.options ?? []).filter((o) => next.includes(o)).join("\n") };
    });
  }

  function updateField(formId: string, next: DraftField) {
    setSheets((s) => {
      const sh = s[formId];
      if (!sh?.draft) return s;
      const d = sh.draft;
      const fields = d.fields.some((x) => x.field_id === next.field_id)
        ? d.fields.map((x) => (x.field_id === next.field_id ? { ...x, ...next } : x))
        : [...d.fields, { ...next, extra: true }]; // 더한 칸은 처음 고칠 때 초안 목록에 들어간다(자리는 withExtras가 정한다)
      return { ...s, [formId]: { ...sh, draft: { ...d, fields } } };
    });
  }

  /** 예시를 넣었으면 true, 만들지 못했으면 false, 서버에 닿지 않거나 요청이 실패하면 null */
  async function exampleOne(formId: string, f: DraftField): Promise<boolean | null> {
    setWorking(f.field_id);
    setFieldMsg((m) => ({ ...m, [f.field_id]: "" }));
    try {
      const r = await apiFetch("/api/applications/draft/example", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ...requestBody(formId), field_id: f.field_id }),
      });
      if (!r.ok) throw new Error(await errorText(r));
      const d = (await r.json()) as DraftField;
      if (d.example === "OK") {
        setTexts((t) => ({ ...t, [f.field_id]: d.text }));
        updateField(formId, { ...f, status: "EXAMPLE", text: d.text });
        setFieldMsg((m) => ({ ...m, [f.field_id]: EXAMPLE_OK }));
        return true;
      }
      setFieldMsg((m) => ({ ...m, [f.field_id]: withOwnNote(d.example, EXAMPLE_MSG[d.example ?? ""] ?? "AI 예시를 만들지 못했습니다.") }));
    } catch (e) {
      setFieldMsg((m) => ({ ...m, [f.field_id]: caughtMessage(e) }));
      return null;
    } finally {
      setWorking(null);
    }
    return false;
  }

  /** 비어 있는 문장 칸(서술형)만 차례로 AI 예시를 받는다 */
  async function exampleAll(targets: [string, DraftField][]) {
    setBulk({ done: 0, total: targets.length });
    let n = 0;
    for (const [formId, f] of targets) {
      if ((await exampleOne(formId, f)) === null) break; // 요청이 실패하면 남은 칸도 같은 이유로 오래 기다리게 되어 멈춘다
      setBulk({ done: ++n, total: targets.length });
    }
    setBulk(null);
  }

  async function polish(formId: string, f: DraftField) {
    setWorking(f.field_id);
    setFieldMsg((m) => ({ ...m, [f.field_id]: "" }));
    try {
      const r = await apiFetch("/api/applications/draft/polish", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ...requestBody(formId), field_id: f.field_id, current_text: (texts[f.field_id] ?? "").slice(0, 2000) }),
      });
      if (!r.ok) throw new Error(await errorText(r));
      const d = (await r.json()) as DraftField;
      if (d.polish === "OK") {
        setTexts((t) => ({ ...t, [f.field_id]: d.text }));
        setFieldMsg((m) => ({ ...m, [f.field_id]: "다듬었습니다. 숫자·사실이 맞는지 확인하세요. '[입력 필요]'는 직접 채우세요." }));
      } else {
        setFieldMsg((m) => ({ ...m, [f.field_id]: withOwnNote(d.polish, POLISH_MSG[d.polish ?? ""] ?? "다듬지 못했습니다.") }));
      }
    } catch (e) {
      setFieldMsg((m) => ({ ...m, [f.field_id]: caughtMessage(e) }));
    } finally {
      setWorking(null);
    }
  }

  async function exportFile() {
    const ready = group.filter((g) => sheets[g.form_id]?.draft);
    if (!ready.length) return;
    const tableIds = new Set(ready.flatMap((g) => Object.keys(sheets[g.form_id]?.preview?.tables ?? {})));
    const fields = allFields();
    const values = Object.fromEntries(fields.filter((f) => writable(f) || isChoice(f) || tableIds.has(f.field_id))
      .map((f) => [f.field_id, (texts[f.field_id] ?? "").slice(0, tableIds.has(f.field_id) ? 8000 : 2000)])
      .filter(([id, v]) => (tableIds.has(id) ? v.trim() && v !== "[]" : v.trim())));
    if (!Object.keys(values).length) {
      setExportMsg({ text: "채울 값이 없습니다. 칸을 먼저 채운 뒤 받아 주세요.", error: true });
      return;
    }
    setExporting(true);
    setExportMsg(null);
    try {
      const extras = ready.flatMap((g) => sheets[g.form_id]?.extras ?? []);
      const { body, headers } = await formBody(ready.map((g) => g.form_id), values, extras);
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
      setExportMsg({
        text: `${name} 파일을 받았습니다. ${ready.length > 1 ? `서식 ${ready.length}개에 ` : ""}${report.filled}칸을 채웠습니다.` +
          (report.rebuilt ? " PDF·DOCX 양식이라 표를 다시 만든 한글 파일입니다. 모양이 원본과 다를 수 있으니 원본과 맞춰 보세요." : "") +
          (report.skipped.length ? " 아래 '받은 파일에서 직접 채울 곳'은 한글에서 채워 주세요." : ""),
        error: false,
      });
    } catch (e) {
      setExportMsg({ text: caughtMessage(e), error: true });
    } finally {
      setExporting(false);
    }
  }

  async function copyAll() {
    const parts = group.map((g) => {
      const s = sheets[g.form_id];
      if (!s?.draft) return "";
      const lines = withExtras(s.draft.fields, s.extras).map((f) => {
        const shape = s.preview?.tables?.[f.field_id];
        if (shape) { // 표는 머리글 줄과 행마다 한 줄(| 로 나눔)
          const rows = tableValue(texts[f.field_id] ?? "", shape).filter((r) => r.some((c, j) => !(shape.rows && j === 0) && c.trim()));
          return `${dispLabel(f.label)}:\n${[shape.columns, ...rows].map((r) => r.join(" | ")).join("\n")}`;
        }
        const t = (texts[f.field_id] || "").replace(/\n/g, ", ");
        const ex = f.status === "EXAMPLE" && t === f.text ? "[예시] " : ""; // 고치지 않은 예시는 표시를 남긴다
        return `${f.group ? `[${f.group}] ` : ""}${dispLabel(f.label)}: ${ex}${t}`;
      });
      return `${s.draft.form_name}\n\n${lines.join("\n")}`;
    });
    try {
      await navigator.clipboard.writeText(parts.filter(Boolean).join("\n\n"));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("복사하지 못했습니다. 칸을 직접 선택해 복사해 주세요.");
    }
  }

  // ── 화면 계산 ──
  const noAutoForm = forms !== null && forms.forms.length === 0;
  const fileGroups = new Map<string, FormInfo[]>();
  for (const f of allForms) fileGroups.set(fileKey(f), [...(fileGroups.get(fileKey(f)) ?? []), f]);
  const loaded = group.filter((g) => sheets[g.form_id]?.draft);

  type Row = { formId: string; formName: string; f: DraftField; into: boolean | null; why?: string };
  const body: Row[] = [];
  const manualRows: Row[] = [];
  for (const g of loaded) {
    const s = sheets[g.form_id];
    const d = s.draft as Draft;
    const fillable = new Set([...(s.preview?.fillable ?? []), ...(s.preview?.tickable ?? []), ...Object.keys(s.preview?.tables ?? {})]);
    const skipWhy = new Map((s.preview?.skipped ?? []).map((x) => [x.field_id, x.reason]));
    for (const f of withExtras(d.fields, s.extras)) {
      const into = s.preview ? fillable.has(f.field_id) : null;
      const row = { formId: g.form_id, formName: d.form_name, f, into, why: skipWhy.get(f.field_id) };
      (into === false ? manualRows : body).push(row);
    }
  }
  const inputs = body.filter((r) => writable(r.f) || isChoice(r.f) || shapeOf(r.formId, r.f.field_id));
  const done = inputs.filter((r) => {
    const shape = shapeOf(r.formId, r.f.field_id);
    return shape ? tableFilled(texts[r.f.field_id] ?? "", shape) : (texts[r.f.field_id] ?? "").trim();
  }).length;
  const aiTargets: [string, DraftField][] = body
    .filter((r) => r.f.kind === "narrative" && writable(r.f) && r.f.can_example !== false && !(texts[r.f.field_id] ?? "").trim())
    .map((r) => [r.formId, r.f]);
  const rebuilt = loaded.some((g) => sheets[g.form_id].preview?.rebuilt);
  const checksBy = new Map<string, Check[]>();
  for (const g of loaded) for (const c of sheets[g.form_id].draft?.checks ?? []) checksBy.set(c.field_id, [...(checksBy.get(c.field_id) ?? []), c]);
  const reviewFixed = loaded.reduce((n, g) => n + (sheets[g.form_id].draft?.review.status === "OK" ? sheets[g.form_id].draft?.review.applied.length ?? 0 : 0), 0);
  const firstDraft = loaded.length ? sheets[loaded[0].form_id].draft : null;

  function renderRow(r: Row, i: number, rows: Row[], manualList: boolean) {
    const { f, formId } = r;
    const prev = rows[i - 1];
    const formHead = rows.length && (i === 0 || prev.formId !== formId) && loaded.length > 1 ? `${DOC_TYPE[sheets[formId]?.draft?.document_type ?? ""] ?? ""} · ${r.formName}` : null;
    const head = !manualList && f.section && (f.section !== prev?.f.section || prev?.formId !== formId) ? dispLabel(f.section) : null;
    const [statusLabel, cls] = STATUS[f.status];
    const narrative = f.kind === "narrative";
    const canWrite = writable(f);
    const choice = isChoice(f);
    const manual = f.status === "MANUAL";
    const ai = canWrite && f.can_example !== false; // 개인정보·보기·표 칸은 서버 규칙이 false로 준다
    const text = texts[f.field_id] ?? "";
    const picked = text.split("\n").filter(Boolean);
    const shape = shapeOf(formId, f.field_id);
    if (shape && !manualList) {
      const grid = tableValue(text, shape);
      const edit = (i: number, j: number, v: string) => setTable(f, grid.map((row, a) => (a === i ? row.map((c, b) => (b === j ? v : c)) : row)));
      return (
        <div key={f.field_id}>
          {formHead && <div className="fs-form">{formHead}</div>}
          {head && <div className="fs-section">{head}</div>}
          <div className="fs-row table">
            <div className="fs-label">
              {f.group ? <span className="fs-group">{dispLabel(f.group)}</span> : null}
              {f.display ?? dispLabel(f.label)}
            </div>
            <div className="fs-value">
              <div className="fs-table-wrap">
                <table className="fs-table">
                  <thead>
                    <tr>{shape.columns.map((c, j) => <th key={j}>{dispLabel(c)}</th>)}{!shape.rows && <th aria-label="행 지우기" />}</tr>
                  </thead>
                  <tbody>
                    {grid.map((row, i) => (
                      <tr key={i}>
                        {row.map((c, j) =>
                          shape.rows && j === 0 ? <th key={j} scope="row">{dispLabel(c)}</th>
                            : shape.skip.includes(j) ? <td key={j} className="muted">{shape.rows ? "" : i + 1}</td>
                            : (
                              <td key={j}>
                                <input value={c} maxLength={300} aria-label={`${dispLabel(f.label)} ${i + 1}행 ${dispLabel(shape.columns[j])}`}
                                  onChange={(e) => edit(i, j, e.target.value)} />
                              </td>
                            ))}
                        {!shape.rows && (
                          <td className="fs-table-del">
                            {grid.length > 1 && (
                              <button type="button" className="link" aria-label={`${i + 1}행 지우기`}
                                onClick={() => setTable(f, grid.filter((_, a) => a !== i))}>지우기</button>
                            )}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="fs-tools">
                {!shape.rows && grid.length < shape.capacity && (
                  <button type="button" className="btn small" onClick={() => setTable(f, [...grid, shape.columns.map(() => "")])}>행 추가</button>
                )}
                <span className="fs-file ok">HWP 표에 들어감{shape.rows ? "" : ` · ${shape.capacity}행까지`}</span>
                {!shape.rows && grid.length >= shape.capacity && <span className="fs-file">양식의 빈 행을 다 썼습니다. 더 쓸 행은 한글에서 표에 행을 늘려 주세요.</span>}
              </div>
            </div>
          </div>
        </div>
      );
    }
    return (
      <div key={f.field_id}>
        {formHead && <div className="fs-form">{formHead}</div>}
        {head && <div className="fs-section">{head}</div>}
        <div className={`fs-row${narrative ? " narrative" : ""}`}>
          <div className="fs-label">
            {f.group ? <span className="fs-group">{dispLabel(f.group)}</span> : null}
            {f.display ?? dispLabel(f.label)}{f.unit ? ` (${f.unit})` : ""}
            {f.required && <span className="fs-req" title="필수">*</span>}
          </div>
          <div className="fs-value">
            {choice && r.into ? (
              <div className="row" style={{ marginTop: 0 }}>
                {(f.options ?? []).map((o) => (
                  <label key={o} className="check choice">
                    <input type="checkbox" checked={picked.includes(o)} onChange={(e) => toggleOption(f, o, e.target.checked)} /> {o}
                  </label>
                ))}
              </div>
            ) : !canWrite ? (
              <div className="muted">
                {choice ? `보기: ${(f.options ?? []).join(" / ")} — 한글 파일에서 해당 보기에 표시해 주세요.` : `표${f.columns?.length ? `(${f.columns.join(" · ")})` : ""} — 한글 파일의 표에 직접 채워 주세요.`}
              </div>
            ) : narrative ? (
              <textarea value={text} rows={5} maxLength={2000} aria-label={f.label} placeholder={f.hint ?? ""}
                onChange={(e) => onType(f, e.target.value)} />
            ) : (
              <input value={text} aria-label={f.label} maxLength={2000}
                placeholder={f.unit ? `숫자만 · 단위 ${f.unit}` : !ai ? "직접 입력(AI에 보내지 않습니다)" : f.hint ?? ""}
                onChange={(e) => onType(f, e.target.value)} />
            )}
            <div className="fs-tools">
              {/* 출처 표시는 자동·AI가 넣은 글을 아직 고치지 않았을 때만(사용자가 고치면 사용자 글이다) */}
              {(f.status === "AUTO" || f.status === "EXAMPLE") && text.trim() && text === f.text && <span className={`badge ${cls}`}>{statusLabel}</span>}
              {fromMemory[f.field_id] && text.trim() && <span className="badge">기억한 회사 정보</span>}
              {ai && (
                <button type="button" className="btn small" disabled={working !== null} onClick={() => exampleOne(formId, f)}>
                  {working === f.field_id ? "쓰는 중…" : text.trim() ? "AI 예시로 바꾸기" : "AI 예시로 채우기"}
                </button>
              )}
              {ai && narrative && text.trim() && (
                <button type="button" className="btn small" disabled={working !== null} onClick={() => polish(formId, f)}>
                  {working === f.field_id ? "다듬는 중…" : "문장 다듬기"}
                </button>
              )}
              {r.into === true && (canWrite || choice) && <span className="fs-file ok">{choice ? "HWP에 ■로 표시" : "HWP에 들어감"}</span>}
              {manualList && r.why && (canWrite || choice) && <span className="fs-file">{r.why}</span>}
            </div>
            {fieldMsg[f.field_id] && <div className="meta">{fieldMsg[f.field_id]}</div>}
            {!manual && f.note && f.status !== "BLANK" && f.status !== "EXAMPLE" && <div className="meta">{f.note}</div>}
            {checksBy.get(f.field_id)?.map((c) => <div key={c.code} className="errs">{c.message}</div>)}
          </div>
        </div>
      </div>
    );
  }

  return (
    <main>
      <div className="muted">
        <Link href="/find">← 공고 찾기</Link> · <Link href={`/notices/${seg}`}>공고 상세</Link>
      </div>
      <h1 title={`공고 번호 ${id}`}>신청서 만들기</h1>
      {title && <div className="meta">{title}</div>}
      <div className="banner info">
        참고용 초안입니다. 받은 파일을 직접 확인·수정한 뒤 제출하세요. 시스템이 대신 제출하지 않고, 쓴 내용을 서버에 저장하지 않습니다.
        쓰던 내용은 이 브라우저에만 {DRAFT_DAYS}일 동안 임시 저장하고(직접 입력 칸 제외), 기업명·연락처 같은 회사 기본 정보는 다른 공고에서도 쓰도록 기억합니다.
        {memoryCount > 0 && <> <button type="button" className="link" onClick={forgetMemory}>기억한 회사 정보 지우기({memoryCount})</button></>}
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
        {formsError && !needLogin && <ErrorBanner onRetry={() => (setFormsError(null), setTries((n) => n + 1))}>양식 목록을 불러오지 못했습니다: {formsError}</ErrorBanner>}
        {noAutoForm && (
          <p className="muted">
            이 공고의 첨부에서 신청서·사업계획서 양식을 찾지 못했습니다{id.startsWith("KSTARTUP") ? "(K-Startup 공고는 첨부를 모으지 않습니다)" : id.startsWith("SMES24") ? "(중소벤처24 공고는 첨부를 모으지 않습니다)" : ""}.{" "}
            {detailUrl ? <a href={detailUrl} target="_blank" rel="noreferrer">공고 원문</a> : "공고 원문"}에서 양식을 받아 아래에 넣어 주세요.
          </p>
        )}
        {fileGroups.size > 0 && (
          <div className="row">
            {[...fileGroups.entries()].map(([key, fs]) => (
              <label key={key} className="check choice">
                <input type="radio" name="form" checked={selected === key} disabled={busy} onChange={() => setSelected(key)} />
                {fs.map((f) => `${DOC_TYPE[f.document_type] ?? f.document_type} · ${f.name || f.file_name}`).join(" + ")}
                <span className="muted" style={{ fontWeight: 400 }}>
                  ({fs[0].source === "USER_UPLOAD" ? "올린 양식" : "공고 첨부"}, {fs[0].file_name}, 항목 {fs.reduce((n, f) => n + f.fields_detected, 0)}개)
                </span>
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
          <div className="meta">
            직접 서명할 서류: {forms.sign_yourself.join(", ")}. 동의 내용은 쓰지 않습니다. 신청서와 같은 파일에 들어 있으면 받은 파일의 서명란에
            업체명·대표자 이름이 함께 들어갈 수 있으니, 서명·날인은 직접 해 주세요.
          </div>
        )}

        <div className="panel" style={{ marginTop: 16, borderStyle: "dashed" }}>
          <strong>양식 넣기</strong>
          <div className="muted" style={{ marginTop: 4 }}>
            {noAutoForm ? "공고 원문에서 받은 신청서·사업계획서 파일을 넣으면 그 양식의 칸을 보여 드립니다." : "다른 양식을 쓰려면 파일을 넣으세요."}{" "}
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

      {busy && !loaded.length && <div className="muted" style={{ marginTop: 12 }}>양식 칸을 불러오는 중…</div>}
      {error && <div className="errs" style={{ marginTop: 8 }}>{error}</div>}
      {group.map((g) => sheets[g.form_id]?.error && <div key={g.form_id} className="errs" style={{ marginTop: 8 }}>{g.name}: {sheets[g.form_id].error}</div>)}

      {firstDraft && (
        <section className="panel" id="draft-result">
          <div className="card-head">
            <h2>2. 작성 · {loaded.length > 1 ? `${loaded.map((g) => DOC_TYPE[g.document_type] ?? g.name).join(" + ")} (한 파일)` : firstDraft.form_name}</h2>
            <span className="row" style={{ marginTop: 0 }}>
              <span className="badge SATISFIED">작성 {done}/{inputs.length}</span>
              <button type="button" className="btn primary" disabled={exporting || busy} onClick={exportFile}>
                {exporting ? "양식에 채우는 중…" : "원본 양식으로 받기(HWPX)"}
              </button>
              <button type="button" className="btn" onClick={copyAll}>{copied ? "복사했습니다" : "전체 복사"}</button>
            </span>
          </div>
          <p className="muted">
            아래 칸은 모두 받은 한글 파일에 그대로 들어갑니다. 직접 쓰거나 <strong>AI 예시로 채우기</strong>로 공고에 맞춘 예시를 받아 우리 회사 내용으로 고치세요.
            {loaded.length > 1 && " 같은 파일 안의 서식을 함께 채워 한 파일로 받습니다."}
          </p>
          <OwnModelSwitch note="쓴 글과 기업 조건을 OpenAI로 보내지 않습니다. AI 예시의 품질은 떨어질 수 있습니다" />
          {aiTargets.length > 0 && (
            <div className="row" style={{ marginTop: 4 }}>
              <button type="button" className="btn" disabled={working !== null || bulk !== null} onClick={() => exampleAll(aiTargets)}>
                {bulk ? `AI 예시 쓰는 중… ${bulk.done}/${bulk.total}` : `비어 있는 문장 칸 ${aiTargets.length}개 AI 예시로 채우기`}
              </button>
            </div>
          )}
          {busy && <div className="meta">서식을 불러오는 중…</div>}
          {!busy && (restored || savedAt) && (
            <div className="meta">
              {restored && !savedAt ? `${restored}에 쓰던 내용을 불러왔습니다. ` : savedAt ? `이 브라우저에 임시 저장했습니다(${new Date(savedAt).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" })}). ` : ""}
              <button type="button" className="link" onClick={startOver}>쓴 내용 지우고 처음부터</button>
            </div>
          )}
          {reviewFixed > 0 && <div className="meta">검토 모델이 {reviewFixed}곳을 고쳤습니다.</div>}
          {loaded.map((g) => sheets[g.form_id].previewNote && <div key={g.form_id} className="meta">{sheets[g.form_id].previewNote}</div>)}
          {rebuilt && <div className="meta">PDF·DOCX 양식이라 받을 때 표를 다시 만든 한글 파일이 됩니다. 모양이 원본과 다를 수 있습니다.</div>}
          {exportMsg && <div className={exportMsg.error ? "errs" : "banner info"} style={{ marginTop: 8 }}>{exportMsg.text}</div>}

          <div className="form-sheet">{body.map((r, i) => renderRow(r, i, body, false))}</div>

          {manualRows.length > 0 && (
            <>
              <h2 className="sub" style={{ marginTop: 28 }}>받은 파일에서 직접 채울 곳 {manualRows.length}개</h2>
              <p className="muted">
                원본 양식에서 칸 위치를 정확히 찾지 못했거나 표·보기라 자동으로 넣지 않는 곳입니다. 받은 한글 파일에서 아래 항목을 찾아 채워 주세요.
                글로 쓰는 칸은 여기 써 두면 <strong>전체 복사</strong>로 옮겨 붙일 수 있습니다.
              </p>
              <div className="form-sheet manual">{manualRows.map((r, i) => renderRow(r, i, manualRows, true))}</div>
            </>
          )}
          <div className="banner info" style={{ marginTop: 20 }}>{firstDraft.notice}</div>
        </section>
      )}
    </main>
  );
}
