"use client";
// SCR-02 공고 상세(화면설계서 v3.5). 위: 기본 정보 + 판정 요약 막대. 탭: 원문(SCR-02) · 조건별 검증(SCR-02-1) · 추론 과정(SCR-02-2).
// 판정은 POST /api/eligibility/{id}(규칙 평가기만, 모델 없음). 모델 설명(자격 판정 에이전트)은 추론 과정 탭에서 따로 부르고 판정과 섞지 않는다.
import Link from "next/link";
import { ProvisionalTag } from "./ProvisionalTag";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import AskButton from "@/components/AskButton";
import ChatResult from "@/components/ChatResult";
import { ApplyStageButton } from "@/components/ApplicationBoard";
import { CalendarAdd } from "@/components/DeadlineCalendar";
import { UploadDocButton } from "@/components/DocStatus";
import { DdayBadge, PastYearNote, SaveStar } from "@/components/NoticeBits";
import PathGraph from "@/components/PathGraph";
import ProfileFields from "@/components/ProfileFields";
import ErrorBanner from "@/components/ErrorBanner";
import ErrorReport from "@/components/ErrorReport";
import StatusScreen, { StatusActions } from "@/components/StatusScreen";
import { apiFetch, useAuth } from "@/lib/auth";
import { streamChat, type AgentMode, type ChatProfile } from "@/lib/chat";
import {
  DISCLAIMER,
  PII_WARNING,
  REVIEW_PENDING_REASONS,
  SOURCE,
  reasonLabel,
  STATUS_MARK,
  VALUE_SOURCE,
  verdictView,
  attrLabel,
  condReason,
  day,
  caughtMessage,
  errorMessage,
  isOutage,
  originLabel,
  s,
  safeUrl,
  sectionLabel,
} from "@/lib/labels";
import { loadRegions, regionName, type Region } from "@/lib/regions";
import { EMPTY_PROFILE, loadProfile, PROFILE_CLEARED_EVENT, saveProfile, toApiProfile, type ProfileForm } from "@/lib/profile";
import { DOC_LABEL, docStates, requiredDocs, submitSectionId } from "@/lib/documents";
import { addSaved, type AddResult } from "@/lib/local";
import { useMyDocs } from "@/lib/useMyDocs";
import { noticeSummary, type SelectionResultKind, type SummaryEvidence, type SummaryField } from "@/lib/summary";
import { dedupeRelated } from "@/lib/related";
import { NoticeLinks, type Links } from "./NoticeLinks";
import MailSubmit from "./MailSubmit";
import { mailSubmit } from "@/lib/mailSubmit";
import { staleText } from "@/lib/stale";
import type { AgentEvent } from "@/lib/sse";
import { highlightPhrases } from "@/lib/evidence";
import EvidenceCell from "@/components/EvidenceCell";

export type DetailTab = "source" | "verify" | "reasoning";
type Section = { chunk_id: string; section: string; origin: string; text: string };
type Detail = {
  notice_id: string;
  source_system: string;
  title: string;
  organization: string | null;
  category: string | null;
  deadline: string | null;
  is_open: boolean;
  detail_url: string | null;
  fetched_at: string | null;
  application_start: string | null;
  period_status: string | null;
  apply_url: string | null;
  contact_text: string | null;
  attachments: { count?: number; text_extracted?: number | boolean; preview_only?: number | boolean; note?: string } | null;
  requirements_status: string;
  sections: Section[];
  // 백엔드가 붙이면 보인다
  region?: string | null;
  region_label?: string | null;
  d_day?: number | null;
  target?: string | null;
  related_group_id?: string | null;
  support_amount_max?: number | null; // 목록 카드의 '최대 …만원'과 같은 값(지원 내용 글에서 어림)
};
// GET /api/notices/{id}/related. items=이름이 비슷한 묶음, links=근거가 있는 연결(통합공고·앞뒤 공고)
type Related = {
  notice_id: string;
  title?: string | null;
  organization?: string | null;
  deadline?: string | null;
  d_day?: number | null;
  is_open?: boolean | null;
  region?: string | null;
  region_label?: string | null;
  target?: string | null;
  applicant_target?: string | null;
  category?: string | null;
};
type Check = {
  cond_id: string;
  attribute: string;
  strength: string | null;
  required: { label: string };
  my_value: { value: unknown; source: "INPUT" | "DERIVED" | "MISSING"; field: string | null };
  result: string;
  reason: string;
  evidence: { text: string };
  path: string[] | null;
  flags: string[];
};
type Checks = {
  notice_id: string;
  evaluation_id?: string;
  result: { verdict: string; reasons: string[]; requirements?: { req_id: string; logic: string; status: string; cond_ids: string[] }[]; structured: string; basic_met?: boolean; provisional?: boolean; structure_ok?: boolean; unparsed_text?: { chunk_id: string; label: string; text: string }[] };
  checks: Check[];
  by_result: Record<string, number>;
  by_source: Record<string, number>;
  meta?: { stale?: boolean; disclaimer?: string; data_as_of?: Record<string, string> };
};
type Run = { events: AgentEvent[]; running: boolean; error: string; key: number };

const REQ_STATUS: Record<string, string> = { parsed: "자격 요건 자동 해석 완료", partial: "자격 요건 일부만 자동 해석", unparsed: "자격 요건 원문 확인 필요" };
const LOGIC_LABEL: Record<string, string> = { AND: "모두 충족", OR: "하나만 충족", NOT: "해당하면 제외", EXCEPT: "예외" };
const TAB_LABEL: Record<DetailTab, string> = { source: "원문", verify: "조건별 검증", reasoning: "판정 과정" };
const SME: Record<string, string> = { certified: "중소기업확인서 보유", expected: "중소기업 예정" };
const FIELD_LABEL: Record<string, string> = { region: "지역", business_start_date: "사업 개시일", business_age_years: "업력", birth_date: "대표자 생년월일", founder_age: "대표자 나이", pre_founder: "예비창업자", sme_status: "중소기업 여부", applicant_type: "신청 대상",
  sme_cert_valid_until: "중소기업확인서 유효기간", business_types: "사업 형태", certifications: "보유 인증", employees: "상시 근로자", industry_sectors: "업종", revenue_krw: "매출액" };
const EMPTY_RUN: Run = { events: [], running: false, error: "", key: 0 };

/** 자격 판정·공고 질의 한 묶음을 돌리는 훅. 새로 보내면 앞 결과를 지운다. */
function useChatRun(noticeId: string, agent: AgentMode) {
  const [run, setRun] = useState<Run>(EMPTY_RUN);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  async function start(question: string, profile: ChatProfile, askCount = 0) {
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    setRun((r) => ({ events: [], running: true, error: "", key: r.key + 1 }));
    const err = await streamChat(
      { question, profile, notice_id: noticeId, agent, ask_count: askCount },
      (e) => setRun((r) => ({ ...r, events: [...r.events, e] })),
      ctl.signal,
    );
    setRun((r) => ({ ...r, running: false, error: err }));
  }
  return { run, start, stop: () => abort.current?.abort() };
}

/** 내 값 표시. 지역은 개념 ID를 이름으로 바꾸고, 모르면 '선택한 지역'으로 둔다(내부 코드를 보이지 않는다) */
function shown(v: unknown, field: string | null, regions: Region[] = []): string {
  if (v == null) return "—";
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "boolean") return v ? "예" : "아니오";
  if (field === "sme_status") return SME[String(v)] ?? String(v);
  if (field === "business_age_years") return `${v}년`;
  if (field === "founder_age") return `만 ${v}세`;
  if (field === "employees") return `${v}명`;
  if (field === "revenue_krw") return `${(Number(v) / 1_000_000).toLocaleString()}백만 원`;
  const str = String(v);
  if (field === "region" || str.startsWith("REGION:")) return regionName(regions, str) ?? "선택한 지역";
  return str;
}

const relatedTarget = (r: { target?: string | null; applicant_target?: string | null; category?: string | null }) =>
  r.target ?? r.applicant_target ?? r.category ?? "—";

/** 원문에서 근거 문구를 <mark>로 표시한다. 4자 미만 문구는 너무 흔해서 표시하지 않는다 */
function highlight(text: string, phrases: string[]): React.ReactNode {
  const ps = [...new Set(phrases.map((p) => p.trim()).filter((p) => p.length >= 4))];
  if (!ps.length) return text;
  const re = new RegExp(`(${ps.map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
  return text.split(re).map((part, i) => (ps.includes(part) ? <mark key={i}>{part}</mark> : part));
}

/** 접수 기간 표기. 시작·마감을 모르면 그 쪽을 빼고, 둘 다 모르면 '상시·미정' */
function period(start?: string | null, end?: string | null): string {
  if (start && end) return `${start} ~ ${end}`;
  if (end) return `~ ${end}`;
  if (start) return `${start} ~ (마감 미정)`;
  return "상시·미정";
}

const MAIL_SAVE: Record<AddResult, React.ReactNode> = {
  added: (
    <>
      관심 공고에 추가했습니다. <Link href="/saved">관심 공고 보기</Link> · <Link href="/calendar">캘린더 보기</Link>
    </>
  ),
  already: (
    <>
      이미 관심 공고에 있습니다. <Link href="/saved">관심 공고 보기</Link>
    </>
  ),
  login: (
    <>
      <Link href="/login">로그인</Link>하면 이 공고를 내 관심 공고에 자동으로 추가합니다.
    </>
  ),
  failed: "관심 공고에 추가하지 못했습니다. 아래 ☆ 버튼으로 다시 시도해 주세요.",
};

export default function NoticeDetail({ id, initialTab = "source" }: { id: string; initialTab?: DetailTab }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loadError, setLoadError] = useState("");
  const [tab, setTabState] = useState<DetailTab>(initialTab);
  const [form, setForm] = useState<ProfileForm>(EMPTY_PROFILE);
  const [check, setCheck] = useState<Checks | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState("");
  const [tries, setTries] = useState(0);
  const [judgedForm, setJudgedForm] = useState<ProfileForm | null>(null);
  const [question, setQuestion] = useState("");
  const [reportOpen, setReportOpen] = useState(false);
  const explain = useChatRun(id, "eligibility");
  const qa = useChatRun(id, "notice_qa");
  const [related, setRelated] = useState<Related[] | null>(null);
  const [links, setLinks] = useState<Links | null>(null);
  const [focusChunk, setFocusChunk] = useState("");
  const [regions, setRegions] = useState<Region[]>([]);
  const { ready, session } = useAuth();
  const token = session?.access_token ?? "";

  // 지역 이름 표시용 목록(지역 선택칸과 같은 캐시)
  useEffect(() => {
    if (!ready) return;
    let alive = true;
    loadRegions(token).then((d) => alive && setRegions(d.items));
    return () => {
      alive = false;
    };
  }, [ready, token]);

  // ?chunk=<원문 구역 ID>: 홈의 '직접 확인할 항목'에서 근거 원문으로 바로 온다
  useEffect(() => {
    try {
      setFocusChunk(new URL(window.location.href).searchParams.get("chunk") ?? "");
    } catch {
      /* 주소를 못 읽으면 처음 두 구역만 펼친다 */
    }
  }, []);
  useEffect(() => {
    if (!focusChunk || !detail || tab !== "source") return;
    const el = document.getElementById(`chunk-${focusChunk}`);
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [focusChunk, detail, tab]);

  // ?save=1: 메일의 '관심 공고에 추가'로 왔다. 한 번만 넣고 주소에서 지운다(새로 고침·뒤로 가기에 다시 넣지 않게)
  const [fromMail, setFromMail] = useState<AddResult | null>(null);
  useEffect(() => {
    if (!detail) return;
    const u = new URL(window.location.href);
    if (u.searchParams.get("save") !== "1") return;
    u.searchParams.delete("save");
    window.history.replaceState(null, "", u);
    void addSaved({ notice_id: detail.notice_id, title: detail.title, deadline: detail.deadline, source: detail.source_system, organization: detail.organization })
      .catch((): AddResult => "failed")
      .then(setFromMail);
  }, [detail]);

  // 관련 공고(같은 묶음 후보). 백엔드가 아직 없거나 실패하면 구역을 숨긴다
  useEffect(() => {
    const ctl = new AbortController();
    apiFetch(`/api/notices/${encodeURIComponent(id)}/related`, { signal: ctl.signal })
      .then(async (r) => {
        if (!r.ok) return setRelated(null);
        const d = (await r.json().catch(() => null)) as unknown;
        const list = Array.isArray(d) ? d : ((d as { items?: unknown; related?: unknown } | null)?.items ?? (d as { related?: unknown } | null)?.related);
        setLinks((d as { links?: Links | null } | null)?.links ?? null);
        setRelated(Array.isArray(list) ? dedupeRelated((list as Related[]).filter((x) => x && typeof x.notice_id === "string" && x.notice_id !== id)) : null);
      })
      .catch(() => setRelated(null));
    return () => ctl.abort();
  }, [id]);

  const setTab = (t: DetailTab) => {
    setTabState(t);
    try {
      const u = new URL(window.location.href);
      u.searchParams.set("tab", t);
      window.history.replaceState(null, "", u);
    } catch {
      /* 주소만 못 바꾼다 */
    }
  };

  useEffect(() => {
    const ctl = new AbortController();
    apiFetch(`/api/notices/${encodeURIComponent(id)}`, { signal: ctl.signal })
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        if (r.ok) {
          setDetail(d as Detail);
          setLoadError("");
        }
        else setLoadError(r.status === 404 ? "공고를 찾을 수 없습니다." : errorMessage(d, r.status));
      })
      .catch((e) => {
        if (!ctl.signal.aborted) setLoadError(caughtMessage(e));
      });
    return () => ctl.abort();
  }, [id, tries]);

  const judge = useCallback(
    async (f: ProfileForm) => {
      setChecking(true);
      setCheckError("");
      saveProfile(f);
      try {
        const r = await apiFetch(`/api/eligibility/${encodeURIComponent(id)}`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ profile: toApiProfile(f) }),
        });
        const d = await r.json().catch(() => null);
        if (r.ok) {
          setCheck(d as Checks);
          setJudgedForm(f);
        } else setCheckError(isOutage(r.status) ? "SERVICE_DEGRADED" : errorMessage(d, r.status));
      } catch {
        setCheckError("SERVICE_DEGRADED");
      } finally {
        setChecking(false);
      }
    },
    [id],
  );

  // 탭 사이에서 같은 조건을 쓴다: 공고 찾기에서 넣은 조건으로 바로 판정한다(규칙 평가기만이라 모델 비용이 없다)
  useEffect(() => {
    const p = loadProfile() ?? EMPTY_PROFILE;
    setForm(p);
    void judge(p);
  }, [judge]);
  // 로그아웃하거나 다른 사용자로 바뀌면 화면에 남은 앞사람 조건과 판정도 비운다
  useEffect(() => {
    const reset = () => {
      setForm(EMPTY_PROFILE);
      setCheck(null);
      setJudgedForm(null);
    };
    window.addEventListener(PROFILE_CLEARED_EVENT, reset);
    return () => window.removeEventListener(PROFILE_CLEARED_EVENT, reset);
  }, []);

  function rejudge(ev: React.FormEvent) {
    ev.preventDefault();
    void judge(form);
  }
  function ask(ev: React.FormEvent) {
    ev.preventDefault();
    if (question.trim()) qa.start(question.trim(), toApiProfile(form));
  }

  const rows = check?.checks ?? [];
  // 기본 조건을 충족한 공고에 남은 항목은 입력 칸이 없는 개별 조건이라 "값을 채우라"고 하지 않는다(2026-12-24)
  const allMissing = check?.result.verdict === "NEEDS_CHECK" && !check.result.basic_met && rows.some((c) => c.result === "UNKNOWN" && c.my_value.source === "MISSING");
  const judgedRegion = judgedForm?.region ?? "";
  const profileChanged = judgedForm !== null && JSON.stringify(toApiProfile(form)) !== JSON.stringify(toApiProfile(judgedForm));
  // 형광펜은 원문 문장 근거만. 공고 등록 정보(supt_regin=전국 같은 필드 값)는 원문에 없는 글자라 칠하지 않는다(2026-12-17)
  const evidence = highlightPhrases(rows.map((c) => c.evidence.text));
  const mail = detail ? mailSubmit(detail) : null; // 메일로 접수하는 공고
  const unparsed = detail?.requirements_status === "unparsed" || check?.result.reasons.includes("REQ_UNPARSED");
  // EX-03 버튼: 공고 원문(원본 사이트, 없으면 원문 탭), 오류 제보(임시 저장 R-1: 서버 로컬 파일. 받을 곳은 팀 결정 뒤 바꾼다)
  const unparsedActions = (
    <StatusActions
      items={[
        detail?.detail_url ? { label: "공고 원문", href: detail.detail_url, external: true } : { label: "공고 원문", onClick: () => setTab("source") },
        {
          label: "오류 제보",
          onClick: () => {
            setReportOpen(true);
            setTimeout(() => document.getElementById("report-form")?.scrollIntoView({ behavior: "smooth", block: "center" }), 0);
          },
        },
      ]}
    />
  );
  const verdict = check?.result.verdict;
  const verdictShown = verdict ? verdictView(verdict, check?.result.basic_met) : null;

  return (
    <main>
      <div className="muted">
        <Link href="/find">← 공고 찾기</Link> · <Link href="/find?view=all">전체 공고</Link>
      </div>
      {loadError && (
        <>
          <h1 title={`공고 번호 ${id}`}>공고</h1>
          <ErrorBanner onRetry={() => setTries((n) => n + 1)}>
            공고 정보를 불러오지 못했습니다: {loadError}
            {check ? " 판정과 질문은 아래에서 그대로 쓸 수 있습니다." : ""}
          </ErrorBanner>
        </>
      )}
      {!detail && !loadError && <div className="muted">공고를 불러오는 중…</div>}
      {detail && (
        <section className="panel">
          <div className="card-head">
            <h1 title={`공고 번호 ${detail.notice_id}`}>{detail.title}</h1>
            <span className="row" style={{ marginTop: 0 }}>
              {detail.is_open && <DdayBadge deadline={detail.deadline} dDay={detail.d_day} />}
              {!detail.is_open && <span className="ex-badge">마감</span>}
              {/* '검수 전'은 바로 아래 판정 막대가 알려 배지로 되풀이하지 않는다(2026-12-15) */}
              {detail.requirements_status && detail.requirements_status !== "unparsed" && REQ_STATUS[detail.requirements_status] && (
                <span className="ex-badge">{REQ_STATUS[detail.requirements_status]}</span>
              )}
            </span>
          </div>
          <div className="meta">
            {detail.organization ?? "주관 기관 원문 확인"}
            {detail.category ? ` · ${detail.category}` : ""}
            {(detail.region_label ?? detail.region) ? ` · 지역 ${detail.region_label ?? detail.region}` : ""} · 접수 {period(detail.application_start, detail.deadline)}
            <br />
            출처 {SOURCE[detail.source_system] ?? detail.source_system} · 수집 {detail.fetched_at ? day(detail.fetched_at) : "시각 정보 없음"}
            {detail.detail_url && (
              <>
                {" · "}
                <a href={safeUrl(detail.detail_url)} target="_blank" rel="noreferrer">
                  공고 원문
                </a>
              </>
            )}
            {detail.apply_url && detail.apply_url !== detail.detail_url && (
              <>
                {" · "}
                <a href={safeUrl(detail.apply_url)} target="_blank" rel="noreferrer">
                  신청 페이지
                </a>
              </>
            )}
          </div>
          {detail.is_open && <PastYearNote title={detail.title} deadline={detail.deadline} />}
          <div className="row card-actions">
            <SaveStar
              notice={{ notice_id: detail.notice_id, title: detail.title, deadline: detail.deadline, source: detail.source_system, organization: detail.organization, apply_url: detail.apply_url, detail_url: detail.detail_url }}
            />
            <AskButton noticeId={detail.notice_id} title={detail.title} />
            {detail.is_open && (
              <CalendarAdd
                notice={{ notice_id: detail.notice_id, title: detail.title, deadline: detail.deadline, source: detail.source_system, organization: detail.organization }}
              />
            )}
            <ApplyStageButton
              notice={{ notice_id: detail.notice_id, title: detail.title, deadline: detail.deadline, source: detail.source_system, organization: detail.organization, apply_url: detail.apply_url, detail_url: detail.detail_url }}
            />
          </div>
        </section>
      )}

      {fromMail && <div className={`banner${fromMail === "failed" ? "" : " info"}`} role="status">{MAIL_SAVE[fromMail]}</div>}
      {detail && links && <NoticeLinks links={links} detailUrl={detail.detail_url} />}
      {detail && mail && <MailSubmit key={detail.notice_id} notice={detail} info={mail} />}
{detail && (
  <AtAGlance
    detail={detail}
    onShowChunk={(c) => {
      setTab("source");
      setFocusChunk(c);
      setTimeout(() => document.getElementById(`chunk-${c}`)?.scrollIntoView({ behavior: "smooth", block: "start" }), 0);
    }}
  />
)}
      {detail && (
        <DocChecklist
          detail={detail}
          uid={session?.user.id ?? null}
          onShowChunk={(c) => {
            setTab("source");
            setFocusChunk(c);
            // 같은 구역을 두 번 누르면 focusChunk가 그대로라 효과가 안 돈다: 직접 스크롤
            setTimeout(() => document.getElementById(`chunk-${c}`)?.scrollIntoView({ behavior: "smooth", block: "start" }), 0);
          }}
        />
      )}

      {/* 판정 요약 막대: 판정 배지와 조건 개수. 예외 배지(.ex-badge)와 모양이 다르다 */}
      <section className="panel verdict-bar" aria-live="polite">
        {checking && <span className="muted">판정 중…</span>}
        {!checking && check && verdictShown && (
          <>
            <span className={`badge ${verdictShown.key}`}>{verdictShown.mark}</span>{" "}
            <ProvisionalTag on={check.result.provisional} structureOk={check.result.structure_ok} />{" "}
            {rows.length === 0 ? (
              <span>
                {check.result.reasons.some((x) => REVIEW_PENDING_REASONS.has(x))
                  ? "이 공고의 자격 요건은 아직 검수 전이라 자동으로 판정하지 않았습니다."
                  : "이 공고 원문에서 자동으로 따질 자격 조건을 찾지 못했습니다."}{" "}
                아래 원문에서 신청 대상을 직접 확인하세요.
              </span>
            ) : (
              <>
                <span>
                  조건 {rows.length}개: ✓ 충족 {check.by_result.SATISFIED ?? 0} · ✕ 미충족 {check.by_result.UNSATISFIED ?? 0} · ? 모름 {check.by_result.UNKNOWN ?? 0}
                </span>{" "}
                <span className="muted">
                  · 내 값 입력 {check.by_source.INPUT ?? 0} · 도출 {check.by_source.DERIVED ?? 0} · 미입력 {check.by_source.MISSING ?? 0}
                </span>
              </>
            )}
            <div className="muted">{check.meta?.disclaimer ?? DISCLAIMER}</div>
          </>
        )}
        {!checking && checkError && checkError !== "SERVICE_DEGRADED" && <div className="banner">{checkError}</div>}
      </section>
      {checkError === "SERVICE_DEGRADED" && (
        <StatusScreen code="SERVICE_DEGRADED" action={<StatusActions items={[{ label: "다시 시도", disabled: checking, onClick: () => void judge(form) }]} />} />
      )}
      {check?.meta?.stale && (
        <div className="banner stale" role="status">
          {staleText(check.meta.data_as_of)}
        </div>
      )}

      <div className="row tabs" role="tablist" aria-label="공고 상세">
        {(Object.keys(TAB_LABEL) as DetailTab[]).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} className={`tab ${tab === t ? "on" : ""}`} onClick={() => setTab(t)}>
            {TAB_LABEL[t]}
          </button>
        ))}
      </div>

      {tab === "source" && (
        <section className="panel" role="tabpanel">
          <h2>원문</h2>
          <div className="muted">
            정리된 원문 구역입니다. 판정 근거로 쓴 문구는 <mark>표시</mark>합니다.
            {detail && (
              <>
                {" "}
                출처 {SOURCE[detail.source_system] ?? detail.source_system} · 수집 {detail.fetched_at ? day(detail.fetched_at) : "시각 정보 없음"}
              </>
            )}
          </div>
          {/* 검수 전 안내는 위 판정 막대에 있다. 원문 탭에는 오류 제보만 작게 둔다(2026-12-15) */}
          {unparsed && (
            <div className="muted">
              원문 정리가 이상하면{" "}
              <button type="button" className="link" onClick={() => { setReportOpen(true); setTimeout(() => document.getElementById("report-form")?.scrollIntoView({ behavior: "smooth", block: "center" }), 0); }}>
                오류 제보
              </button>
              로 알려 주세요.
            </div>
          )}
          {unparsed && reportOpen && (
            <ErrorReport noticeId={id} evaluationId={check?.evaluation_id} reasonCodes={check?.result.reasons} onClose={() => setReportOpen(false)} />
          )}
          {detail?.attachments && (
            <div className="muted">
              첨부 {s(detail.attachments.count ?? 0)}개
              {detail.attachments.text_extracted != null ? ` · 텍스트 추출 ${s(detail.attachments.text_extracted)}` : ""}
              {detail.attachments.preview_only ? ` · 미리보기만 ${s(detail.attachments.preview_only)}` : ""}
              {detail.attachments.note ? ` · ${detail.attachments.note}` : ""}
            </div>
          )}
          {detail?.contact_text && <div className="meta">문의: {detail.contact_text}</div>}
          {detail && detail.sections.length === 0 && <div className="muted">정리된 원문 구역이 없습니다. 공고 원문 링크에서 확인하세요.</div>}
          {detail?.sections.map((sec, i, all) => {
            // 같은 제목 구역이 이어지면 '2/3'처럼 순번을 붙인다(같은 제목이 세 번 나란히 보이지 않게)
            const name = `${sectionLabel(sec.section)}|${sec.origin}`;
            const same = all.filter((x) => `${sectionLabel(x.section)}|${x.origin}` === name);
            const nth = same.length > 1 ? `${same.indexOf(sec) + 1}/${same.length}` : "";
            return (
            <details
              key={sec.chunk_id}
              id={`chunk-${sec.chunk_id}`}
              className={focusChunk === sec.chunk_id ? "chunk hit" : undefined}
              open={i < 2 || focusChunk === sec.chunk_id}
            >
              <summary title={sec.section}>
                {sectionLabel(sec.section)} <span className="muted">({originLabel(sec.origin)}){nth ? ` · ${nth}` : ""}</span>
              </summary>
              <div className="chunk-text">{highlight(sec.text, evidence)}</div>
            </details>
            );
          })}
        </section>
      )}

      {tab === "verify" && (
        <>
          <form className="panel" id="verify-form" onSubmit={rejudge}>
            <h2>내 기업 조건</h2>
            <div className="muted">값을 바꾸고 다시 판정하면 아래 표가 바뀝니다. 비워 둔 칸은 &lsquo;모름&rsquo;입니다. {PII_WARNING}</div>
            <ProfileFields form={form} onChange={setForm} />
            <div className="row">
              <button className="primary" disabled={checking}>
                {checking ? "판정 중…" : "다시 판정"}
              </button>
            </div>
          </form>
          {allMissing && (
            <StatusScreen
              code="INSUFFICIENT_PROFILE"
              action={
                <StatusActions
                  items={[
                    {
                      label: "값 입력",
                      onClick: () => {
                        const f = document.getElementById("verify-form");
                        f?.scrollIntoView({ behavior: "smooth", block: "start" });
                        (f?.querySelector("input, select") as HTMLElement | null)?.focus();
                      },
                    },
                    { label: "확인 필요 공고 보기", href: "/find" },
                  ]}
                />
              }
            />
          )}
          {unparsed && <StatusScreen code="REQ_UNPARSED" action={unparsedActions} />}
          {unparsed && reportOpen && (
            <ErrorReport noticeId={id} evaluationId={check?.evaluation_id} reasonCodes={check?.result.reasons} onClose={() => setReportOpen(false)} />
          )}
          <section className="panel" role="tabpanel">
            <h2>조건별 검증</h2>
            {rows.length === 0 && !checking && <div className="muted">이 공고에서 자동 판정에 쓰는 조건이 없습니다. 원문 탭에서 자격 요건을 확인하세요.</div>}
            {rows.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>조건</th>
                      <th>공고 요구(근거)</th>
                      <th>내 값</th>
                      <th>값 출처</th>
                      <th>결과</th>
                      <th>판정 이유</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((c) => (
                      <tr key={c.cond_id}>
                        <td>
                          {attrLabel(c.attribute)}
                          {c.strength === "soft" && <span className="muted"> (참고)</span>}
                          {c.flags?.includes("auto") && (
                            <span className="muted" title="사람 검수 전, 9B 모델과 규칙이 같은 조건을 찾아 자동으로 확인했습니다">
                              {" "}
                              (자동 확인)
                            </span>
                          )}
                        </td>
                        <td>
                          <EvidenceCell text={c.evidence.text || c.required.label} />
                        </td>
                        <td>{shown(c.my_value.value, c.my_value.field, regions)}</td>
                        <td>
                          <span className={`src ${c.my_value.source}`}>{VALUE_SOURCE[c.my_value.source]}</span>
                        </td>
                        <td>
                          <span className={`badge ${c.result}`}>{STATUS_MARK[c.result] ?? c.result}</span>
                        </td>
                        <td className="ev">{condReason(c.reason) || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="muted">값 출처: 입력 = 직접 넣은 값, 도출 = 다른 입력에서 계산한 값(개시일 → 업력, 생년월일 → 나이), 미입력 = 값 없음(모름).</div>
          </section>
        </>
      )}

      {profileChanged && <div className="banner" role="status">입력값이 바뀌었습니다. 표시된 결과와 추론은 마지막 판정 기준입니다. 조건별 검증 탭에서 다시 판정해 주세요.</div>}

      {tab === "reasoning" && (
        <section className="panel" role="tabpanel">
          <h2>판정 과정</h2>
          <div className="muted">넣은 조건을 공고 조건과 맞춰 본 순서입니다. 맨 아래 각이의 설명은 이 판정을 바꾸지 않습니다.</div>
          <ol className="steps">
            <li>
              <strong>내가 넣은 조건</strong>
              <div className="muted">
                {Object.entries(judgedForm ? toApiProfile(judgedForm) : {})
                  .filter(([, v]) => v != null)
                  .map(([k, v]) => `${FIELD_LABEL[k] ?? k} ${shown(v, k, regions)}`)
                  .join(" · ") || "입력한 값이 없습니다(모두 모름)."}
              </div>
            </li>
            <li>
              <strong>같은 기준으로 맞추기</strong>
              <div className="muted">&lsquo;송파구는 서울에 속한다&rsquo;처럼 지역·기업 유형을 공고와 같은 기준으로 맞춥니다.</div>
              <ul className="why">
                {rows.filter((c) => c.path?.length).map((c) => (
                  <li key={c.cond_id}>
                    {attrLabel(c.attribute)}: {c.path!.join(" → ")}
                  </li>
                ))}
                {!rows.some((c) => c.path?.length) && <li className="muted">맞출 조건이 없습니다.</li>}
              </ul>
            </li>
            <li>
              <strong>관계 그래프</strong>
              <div className="muted">
                공고가 자격 요건, 조건, 법령 정의로 이어지는 모습입니다. {judgedRegion ? "굵은 선은 내 지역에서 공고 지역으로 가는 길입니다." : "지역을 넣고 판정하면 내 지역에서 가는 길이 함께 보입니다."}
              </div>
              <PathGraph noticeId={id} region={judgedRegion || undefined} />
            </li>
            <li>
              <strong>조건마다 비교</strong>
              {rows.length === 0 && <div className="muted">자동으로 비교한 조건이 없습니다(자격 요건 검수 전).</div>}
              <ul className="why">
                {rows.map((c) => (
                  <li key={c.cond_id}>
                    {STATUS_MARK[c.result] ?? c.result} {attrLabel(c.attribute)}: {c.required.label} — {condReason(c.reason)}
                  </li>
                ))}
              </ul>
            </li>
            <li>
              <strong>최종 판정</strong>
              <div>
                {verdictShown ? <span className={`badge ${verdictShown.key}`}>{verdictShown.mark}</span> : "—"}{" "}
                <span className="muted">
                  조건 결과를 공고의 &lsquo;모두 충족&rsquo;·&lsquo;하나만 충족&rsquo; 규칙대로 합쳤습니다.
                  {check?.result.reasons.length ? ` 사유: ${check.result.reasons.map(reasonLabel).filter(Boolean).join(", ")}` : ""}
                </span>
              </div>
              {!!check?.result.requirements?.length && (
                <ul>
                  {check.result.requirements.map((req, index) => (
                    <li key={req.req_id}>
                      요건 {index + 1} ({LOGIC_LABEL[req.logic] ?? req.logic}): {STATUS_MARK[req.status] ?? req.status}
                      <div className="muted">
                        포함 조건: {[...new Set(req.cond_ids.map((id) => attrLabel(rows.find((c) => c.cond_id === id)?.attribute ?? "other")))].join(", ")}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          </ol>

          <h2 className="sub">각이의 설명(선택)</h2>
          <div className="muted">각이가 위 판정을 문장으로 풀어 줍니다. 누를 때만 AI를 부릅니다.</div>
          <div className="row">
            <button type="button" disabled={explain.run.running || checking || !judgedForm} onClick={() => judgedForm && explain.start("이 공고에 내 조건으로 신청 자격이 되는지 확인해 줘", toApiProfile(judgedForm))}>
              {explain.run.running ? "설명 만드는 중…" : "각이 설명 보기"}
            </button>
            {explain.run.running && (
              <button type="button" onClick={explain.stop}>
                중지
              </button>
            )}
          </div>
          {(explain.run.events.length > 0 || explain.run.running) && (
            <ChatResult events={explain.run.events} turnKey={`elig${explain.run.key}`} running={explain.run.running} showNoticeLink={false} />
          )}
          {explain.run.error && <div className="banner">{explain.run.error}</div>}
        </section>
      )}

      {related && related.length > 0 && (
        <section className="panel">
          <h2>비슷한 이름의 공고</h2>
          <div className="muted">제목과 기관이 비슷해 묶은 것일 뿐, 이어진 공고라고 확인된 것은 아닙니다. 같은 사업의 다른 차수이거나 지역판일 수 있으니 원문으로 확인하세요.</div>
          <div className="table-wrap">
            <table className="compare">
              <thead>
                <tr>
                  <th>공고</th>
                  <th>지역</th>
                  <th>마감</th>
                  <th>대상</th>
                </tr>
              </thead>
              <tbody>
                {detail && (
                  <tr className="current">
                    <td>
                      {detail.title} <span className="muted">(이 공고)</span>
                    </td>
                    <td>{detail.region_label ?? detail.region ?? "—"}</td>
                    <td>
                      {detail.deadline ?? "상시·미정"} {detail.is_open && <DdayBadge deadline={detail.deadline} dDay={detail.d_day} />}
                    </td>
                    <td>{relatedTarget(detail)}</td>
                  </tr>
                )}
                {related.map((r) => (
                  <tr key={r.notice_id}>
                    <td>
                      <Link href={`/notices/${encodeURIComponent(r.notice_id)}`} title={`공고 번호 ${r.notice_id}`}>
                        {r.title || "제목 없는 공고"}
                      </Link>
                      {r.organization && <div className="muted">{r.organization}</div>}
                    </td>
                    <td>{r.region_label ?? r.region ?? "—"}</td>
                    <td>
                      {r.deadline ?? "상시·미정"} {r.is_open !== false && <DdayBadge deadline={r.deadline} dDay={r.d_day} />}
                    </td>
                    <td>{relatedTarget(r)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* 아래 질문 상자는 위 '이 공고에 질문'·각이와 같은 일을 해 각이 하나로 모았다(2026-12-15) */}
      {detail && (
        <section className="panel ask-gaki">
          <div>
            <strong>이 공고에서 궁금한 점이 있나요?</strong>
            <div className="muted">신청 방법·제출 서류·일정을 물으면 각이가 공고 원문을 인용해 답합니다.</div>
          </div>
          <AskButton noticeId={detail.notice_id} title={detail.title} className="btn primary" />
        </section>
      )}
    </main>
  );
}

/** 한눈에 보기(2026-12-03 사용자 결정, 팀 검토 전): 지원 규모·자부담·신청 대상·접수·신청 방법·내 판정을 한 카드에.
 *  원문 구역에서 규칙으로 뽑고, 못 찾은 칸은 '원문 확인'으로 둔다. 금액은 지원 내용 구역에서 가장 큰 값이라 총예산일 수도 있어 원문 확인을 붙인다 */
/** 공고 글에 나온 제출 서류와 내 보관함 맞춰 보기(2026-12-03 사용자 결정, 팀 검토 전). 규칙으로 찾은 것이라 원문 확인을 함께 안내한다. */
// 12-21: 서류를 못 찾아도 카드를 숨기지 않고 원문 확인으로 보낸다(숨기면 '낼 서류가 없다'로 읽힌다).
//        발급일이 중요한 서류는 올린 지 30일이 지나면 '발급일 확인'을 붙인다(발급일은 몰라 올린 날로 어림).
function DocChecklist({ detail, uid, onShowChunk }: { detail: Detail; uid: string | null; onShowChunk: (chunkId: string) => void }) {
  const need = useMemo(() => requiredDocs(detail.sections), [detail.sections]);
  const submitId = useMemo(() => submitSectionId(detail.sections), [detail.sections]);
  const have = useMyDocs(uid, need.length > 0);
  const toSource = submitId ? (
    <button type="button" className="link" onClick={() => onShowChunk(submitId)}>
      원문의 신청 방법·제출 서류 구역 보기
    </button>
  ) : detail.detail_url ? (
    <a href={detail.detail_url} target="_blank" rel="noreferrer">
      공고 원문 페이지 열기
    </a>
  ) : null;
  if (need.length === 0) {
    return (
      <section className="panel" id="docs" aria-label="제출 서류 확인">
        <h2 style={{ marginTop: 0 }}>제출 서류 확인</h2>
        <div className="muted">
          공고 글에서 제출 서류를 자동으로 찾지 못했습니다. 낼 서류가 없다는 뜻이 아니니 원문에서 직접 확인하세요.
          {toSource && <> {toSource}</>}
        </div>
      </section>
    );
  }
  const states = have ? docStates(need, have) : null;
  const missing = states?.filter((x) => x.state === "missing").length ?? 0;
  const old = states?.filter((x) => x.state === "old").length ?? 0;
  return (
    <section className="panel" id="docs" aria-label="제출 서류 확인">
      <h2 style={{ marginTop: 0 }}>제출 서류 확인</h2>
      <div className="muted">
        공고 글에서 찾은 제출 서류입니다(규칙으로 찾은 것이라 빠지거나 더 있을 수 있으니 원문의 제출 서류 목록을 꼭 확인하세요).
        {toSource && <> {toSource}</>}
      </div>
      {states && (
        <p className="doc-count" role="status">
          <strong>
            {need.length}개 중 {need.length - missing}개 보유
          </strong>
          {missing > 0 ? ` · 추가 필요 ${missing}개` : " · 찾은 서류를 모두 갖췄습니다"}
          {old > 0 && ` · 발급일 확인 ${old}개`}
        </p>
      )}
      {states && uid ? (
        <ul className="doc-check states">
          {states.map((x) => (
            <li key={x.type} className={x.state === "old" ? "stale" : x.state}>
              <span className="doc-state">{x.state === "missing" ? "추가 필요" : x.state === "old" ? "발급일 확인" : "보유"}</span>
              <span className="doc-name">{DOC_LABEL[x.type]}</span>
              {x.days != null && <span className="muted">올린 지 {x.days}일</span>}
              {x.state !== "have" && <UploadDocButton uid={uid} type={x.type} />}
            </li>
          ))}
        </ul>
      ) : (
        <ul className="doc-check">
          {need.map((t) => (
            <li key={t}>· {DOC_LABEL[t]}</li>
          ))}
        </ul>
      )}
      <div className="muted" style={{ marginTop: 6 }}>
        {uid ? (
          <Link href="/my/docs">마이페이지 필수 서류 보관함 →</Link>
        ) : (
          <>
            <Link href="/login">로그인</Link>하면 마이페이지에 보관한 서류와 맞춰 봅니다.
          </>
        )}
      </div>
    </section>
  );
}

function AtAGlance({ detail, onShowChunk }: { detail: Detail; onShowChunk: (chunkId: string) => void }) {
  const sum = useMemo(() => noticeSummary(detail.sections, detail.attachments, detail.title, {
    application_start: detail.application_start,
    deadline: detail.deadline,
    period_status: detail.period_status,
  }), [detail.sections, detail.attachments, detail.title, detail.application_start, detail.deadline, detail.period_status]);
  const docs = useMemo(() => requiredDocs(detail.sections).map((id) => DOC_LABEL[id] ?? id), [detail.sections]);
  const periodKnown = !!(detail.application_start || detail.deadline);
  const noDateDeadline = detail.period_status === "OPEN_NO_DATE_DEADLINE" && sum.period.evidence.length === 0;
  const periodField = sum.period.status === "needs_confirmation" ? sum.period
    : periodKnown || noDateDeadline ? { ...sum.period, status: "structured" as const } : sum.period;
  const periodValue = sum.period.status === "needs_confirmation" ? null : periodKnown ? (
    <span className="glance-date-value">
      {period(detail.application_start, detail.deadline)}
      {detail.is_open && <DdayBadge deadline={detail.deadline} dDay={detail.d_day} />}
    </span>
  ) : noDateDeadline ? "마감일 미정 · 신청 기간은 공고 원문 확인" : null;
  return (
    <section className="panel at-a-glance" aria-label="한눈에 보기">
      <h2>한눈에 보기</h2>
      <dl className="glance-overview">
        <GlanceField label="사업 목적 및 개요" field={sum.purpose} onShowChunk={onShowChunk} primary />
      </dl>
      <dl className="glance">
        <GlanceField label="지원 내용" field={sum.support} onShowChunk={onShowChunk} />
        <GlanceField label="지원 규모 · 원문 발췌" field={sum.amountField} onShowChunk={onShowChunk} />
        <GlanceField label="자부담 및 지원율" field={sum.selfPayField} onShowChunk={onShowChunk} />
        <GlanceField label="신청 대상 및 주요 자격" field={sum.eligibility} onShowChunk={onShowChunk} />
        <GlanceField label="접수 기간" field={periodField} onShowChunk={onShowChunk} value={periodValue} />
        <GlanceField
          id="glance-selection-result"
          label="선정 결과 발표일"
          field={sum.selectionResult}
          onShowChunk={onShowChunk}
          kindLabel={sum.selectionResult.kind ? SELECTION_RESULT_KIND_LABEL[sum.selectionResult.kind] : undefined}
          note={selectionResultNote(sum.selectionResult.status, sum.selectionResult.kind)}
          confirmationText="복수·단계별 일정 또는 상충하는 표현이 있어 최종 발표일을 하나로 확정하지 않았습니다."
        />
        <GlanceField label="신청 방법" field={sum.applicationMethod} onShowChunk={onShowChunk} />
        <GlanceField label="신청 전 준비사항" field={sum.preparation} onShowChunk={onShowChunk} extra={docs.length ? <ul className="glance-docs">{docs.map((name) => <li key={name}>{name}</li>)}</ul> : null} />
      </dl>
      {sum.attachmentNote && <p className="glance-attachment-note" title={detail.attachments?.note ?? undefined}>{sum.attachmentNote}</p>}
    </section>
  );
}

const GLANCE_STATUS: Record<SummaryField["status"], string> = {
  found: "원문 발췌",
  not_found: "확보 원문에서 미확인",
  attachment_unavailable: "첨부 확인 필요",
  source_unknown: "확인 자료 부족",
  structured: "공고 정보",
  needs_confirmation: "적용 범위 확인 필요",
};
const SELECTION_RESULT_KIND_LABEL: Record<SelectionResultKind, string> = {
  date: "원문 날짜",
  expected: "예정 시기",
  method_only: "발표 방식만 안내",
};
function selectionResultNote(status: SummaryField["status"], kind?: SelectionResultKind): string | undefined {
  if (status === "needs_confirmation") return undefined;
  if (kind === "date") return "공고 원문에 적힌 일정이며 변경될 수 있습니다.";
  if (kind === "expected") return "예정 시기 표현이며 확정 일정이 아닐 수 있습니다.";
  if (kind === "method_only") return "발표 방식만 확인되며 날짜나 시기는 적혀 있지 않습니다.";
  return undefined;
}

const AMOUNT_KIND_LABEL: Record<NonNullable<SummaryEvidence["amountKind"]>, string> = {
  enterprise_cap: "기업별 한도",
  fixed: "정액 표현",
  range: "범위 표현",
  program_budget: "전체 사업 규모",
  sector_cap: "분야별 한도",
  rate_or_match: "지원율·자부담",
  loan: "융자·이차보전",
  unclassified: "유형 미확인",
};
const SUPPORT_KIND_LABEL: Record<NonNullable<SummaryEvidence["supportKind"]>, string> = {
  non_cash: "비금전·현물 지원",
};

function GlanceField({ id, label, field, onShowChunk, primary = false, value, extra, kindLabel, note, confirmationText }: {
  id?: string;
  label: string;
  field: SummaryField;
  onShowChunk: (chunkId: string) => void;
  primary?: boolean;
  value?: React.ReactNode;
  extra?: React.ReactNode;
  kindLabel?: string;
  note?: string;
  confirmationText?: string;
}) {
  const missing = field.status === "attachment_unavailable"
    ? "첨부 원문이 일부 또는 전부 추출되지 않았습니다."
    : field.status === "not_found"
      ? "확보된 원문 구역에서 관련 내용을 찾지 못했습니다."
        : field.status === "needs_confirmation"
          ? confirmationText ?? "원문에서 적용 범위나 유형을 확인해야 합니다."
      : "확인 가능한 원문 구역이 없습니다.";
  return (
    <div id={id} className={primary ? "glance-purpose" : undefined}>
      <dt className="glance-heading">
        <span>{label}</span>
        {kindLabel && <span className="glance-amount-kind">{kindLabel}</span>}
        <span className={`glance-status ${field.status}`}>{GLANCE_STATUS[field.status]}</span>
      </dt>
      <dd>
        {note && <p className="glance-note">{note}</p>}
        {value ?? (field.evidence.length ? field.evidence.map((e) => (
          <div className="glance-evidence" key={`${e.chunk_id ?? e.section}:${e.section}`}>
            {(e.amountKind || e.supportKind) && <span className={`glance-amount-kind${e.amountKind === "unclassified" ? " needs-confirmation" : ""}`}>{e.amountKind ? AMOUNT_KIND_LABEL[e.amountKind] : SUPPORT_KIND_LABEL[e.supportKind!]}</span>}
            <p>{e.text}</p>
            {e.chunk_id && <button type="button" className="glance-source" data-chunk-id={e.chunk_id} title={`원문 청크 ${e.chunk_id}`} onClick={() => onShowChunk(e.chunk_id!)}>
              {sectionLabel(e.section)} · {originLabel(e.origin ?? "API")} 원문 보기
            </button>}
          </div>
        )) : <span className="muted">{missing}</span>)}
        {extra}
      </dd>
    </div>
  );
}
