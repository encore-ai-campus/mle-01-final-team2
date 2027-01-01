"use client";
// SCR-01 공고 찾기(/find, 2026-12-08 홈 화면을 / 에 새로 두면서 옮겼다): 내 기업 조건 → 버튼 판정(POST /api/eligibility, 모델·Router 없이 규칙 평가기만) → 3값 공고 카드.
// 카드의 행동은 공고 상세(SCR-02)의 원문·조건별 검증·추론 과정 탭으로 이어진다. 화면설계서 v3.5 §5 SCR-01.
import { amountLabel } from "@/lib/noticeQuery";
import { RESULT_SORTS, sortResults, type ResultSort } from "@/lib/resultSort";
import Link from "next/link";
import { ProvisionalTag } from "@/components/ProvisionalTag";
import { useEffect, useMemo, useRef, useState } from "react";

import { DdayBadge, DeadlineReminder, MaybeRegionNote, NewBadge, PastYearNote, SaveStar } from "@/components/NoticeBits";
import AskButton from "@/components/AskButton";
import KeyQuestion from "@/components/KeyQuestion";
import NoticeBrowser from "@/components/NoticeBrowser";
import Pager from "@/components/Pager";
import ProfileFields from "@/components/ProfileFields";
import ProfileMeter from "@/components/ProfileMeter";
import StatusScreen, { StatusActions } from "@/components/StatusScreen";
import { apiFetch, useAuth } from "@/lib/auth";
import { ATTR, REVIEW_PENDING_REASONS, SOURCE, VERDICT_MARK, condReason, day, daysLeft, errorMessage, isOutage, reasonLabel, safeUrl, verdictView } from "@/lib/labels";
import { hintText, isGarbled, reasonParts } from "@/lib/reason";
import { staleText } from "@/lib/stale";
import { changedLine, type KeyQuestion as Question } from "@/lib/keyQuestion";
import { clearCondition, isNewSince, loadCondition, saveCondition, useVisitBaseline } from "@/lib/local";
import { clampPage, pageCount, withPage } from "@/lib/paging";
import ScrollTopButton from "@/components/ScrollTopButton";
import { EMPTY_PROFILE, hasPII, isIndividual, loadProfile, PROFILE_CLEARED_EVENT, saveProfile, toApiProfile, type ProfileForm } from "@/lib/profile";

type Cond = { cond_id: string; attribute: string; status: string; strength: string; reason: string };
// 확인 필요 공고에서 사용자가 직접 볼 항목(백엔드가 주면 보인다)
type CheckItem = { kind?: string; label?: string; text: string; source_chunk_id?: string | null; user_value_hint?: string | null };
type Result = {
  notice_id: string;
  verdict: string;
  reasons: string[];
  conditions: Cond[];
  score: number | null;
  title: string | null;
  source: string | null;
  detail_url: string | null;
  deadline: string | null;
  fetched_at: string | null;
  published_at?: string | null;
  application_start?: string | null;
  organization?: string | null;
  support_amount_max?: number | null;
  d_day?: number | null;
  region?: string | null;
  region_label?: string | null;
  checklist?: CheckItem[] | null;
  maybe_other_region?: string | null;
  provisional?: boolean; // 임시 통과(본문 요건 검수 전, 2026-12-09)
  structure_ok?: boolean; // 구조 조건은 맞음, 본문 확인 필요(2026-12-16, 판정은 확인 필요 그대로)
  basic_met?: boolean; // 확인 필요 중 기본 조건 충족 · 개별 조건만 남음(2026-12-17, 판정은 확인 필요 그대로)
  individual_conditions?: string[] | null; // 직접 확인할 공고별 개별 조건 원문
};
type Hint = { field: string; label: string; candidates: number };
type Resp = {
  evaluated: number;
  candidates: number;
  counts: Record<string, number>;
  basic_met_count?: number; // counts.NEEDS_CHECK 중 기본 조건 충족
  missing_inputs?: { field: string; notices: number }[]; // '기본 조건 확인 필요' 공고에서 비어 있는 내 조건(많은 순)
  results: Result[];
  meta?: { stale?: boolean; data_as_of?: Record<string, string> };
  searched?: { notices: number; source: string; include_closed: boolean; with_question: boolean };
  relax_hints?: Hint[];
  reason_codes?: string[];
  // 내 지역과 다른 지역 공고를 뺀 수(백엔드가 주면 보인다). include_other_regions=true로 다시 찾으면 포함한다
  excluded_other_region?: number | null;
  region_filter?: { user_sido_label?: string | null } | null;
  // 개인 신청자 거르기(서버가 top으로 자르기 전에 거른다): mode strict/loose, excluded 뺀 공고 수
  individual_filter?: { mode: string; excluded: number } | null;
};
// 개인 신청자 거르기 단계(2026-12-03 사용자 결정, 팀 검토 전). 기본은 엄격(개인 신청이 충족으로 확인된 공고만)
type IndMode = "strict" | "loose" | "off";
const IND_MODES: { key: IndMode; label: string }[] = [
  { key: "strict", label: "개인 신청 확인된 공고만" },
  { key: "loose", label: "확인 필요 공고도 보기" },
  { key: "off", label: "전체 보기" },
];
// 확인 필요는 둘로 나눠 보인다(2026-12-17 사용자 결정·팀 검토 전): 기본 조건 충족 · 개별 조건 확인 / 기본 조건 확인 필요
type Tab = "ALL" | "ELIGIBLE" | "BASIC_MET" | "NEEDS_CHECK" | "NOT_ELIGIBLE";

// short: 휴대폰에서 탭이 잘리지 않게 줄인 이름(화면 표시만)
const TABS: { key: Tab; label: string; short: string }[] = [
  { key: "ALL", label: "전체", short: "전체" },
  { key: "ELIGIBLE", label: "✓ 조건 충족", short: "✓ 충족" },
  { key: "BASIC_MET", label: "◐ 기본 조건 충족 · 개별 조건 확인", short: "◐ 개별 확인" },
  { key: "NEEDS_CHECK", label: "? 기본 조건 확인 필요", short: "? 확인" },
  { key: "NOT_ELIGIBLE", label: "✕ 조건 미충족", short: "✕ 미충족" },
];
const TOP = 2000; // 판정한 공고 전부(쪽 번호로 나눠 보기). 서버 상한과 같다
const PAGE_SIZE = 10; // 판정 결과 한 쪽에 보일 공고 수(2026-12-14 페이지 번호 방식)
// 빠른 검색어(벤치마킹: 지원금AI·고지원의 분야 버튼). 누르면 검색어로 넣고 바로 찾는다
const QUICK = ["창업", "자금", "R&D", "수출", "마케팅", "시제품", "인력", "교육"];
const CHECK_SHOWN = 2; // '직접 확인할 항목'은 앞 2개만 펼쳐 둔다

/** 접힌 조건 칸에 보일 한 줄 요약 */
function profileSummary(f: ProfileForm, sido: string | null | undefined): string {
  const out: string[] = [];
  if (sido) out.push(sido);
  else if (f.region) out.push("지역 지정");
  if (f.pre_founder === "yes") out.push("예비창업자");
  if (f.pre_founder === "no") out.push("창업 후");
  if (f.business_age_years) out.push(`업력 ${f.business_age_years}년`);
  else if (f.business_start_date) out.push(`개시일 ${f.business_start_date}`);
  if (f.founder_age) out.push(`대표 ${f.founder_age}세`);
  else if (f.birth_date) out.push(`생년월일 입력`);
  if (f.sme_status === "certified") out.push(f.sme_cert_valid_until ? `중소기업확인서(${f.sme_cert_valid_until}까지)` : "중소기업확인서 보유");
  else if (f.sme_status === "expected") out.push("중소기업 예정");
  if (f.employees) out.push(`근로자 ${f.employees}명`);
  if (f.revenue_million) out.push(`매출 ${f.revenue_million}백만원`);
  const n = f.applicant_type.length + f.business_types.length + f.certifications.length;
  if (f.industry_sectors.length) out.push(`업종 ${f.industry_sectors.join(", ")}`);
  if (n) out.push(`유형·인증 ${n}개`);
  return out.length ? out.join(" · ") : "입력한 조건 없음(모두 모름)";
}

/** '직접 확인할 항목' 한 줄: [종류] 원문 문장, 그 아래 내 입력값(비교용, 충족 판정 아님), 근거 원문 링크 */
// '기본 조건 확인 필요' 공고에서 비어 있는 내 조건 → 입력 칸 이름(2026-12-17)
const MISSING_LABEL: Record<string, string> = {
  region: "사업장 지역", region_detail: "시·군·구", business_age: "업력", business_start_date: "사업 개시일", founder_age: "대표 나이",
  birth_date: "대표 생년월일", applicant_type: "신청 대상", pre_founder: "창업 단계", sme_status: "중소기업 여부",
  business_type: "기업 형태", certification: "보유 인증", employee_count: "상시 근로자 수", revenue: "매출액", industry: "업종",
};
/** '기본 조건 확인 필요' 건수(확인 필요에서 기본 조건 충족을 뺀 것) */
const undecidedCount = (r: Resp) => Math.max((r.counts.NEEDS_CHECK ?? 0) - (r.basic_met_count ?? 0), 0);
/** 목적격 조사(받침 있으면 '을', 없으면 '를') */
const objParticle = (word: string) => {
  const ch = word.charCodeAt(word.length - 1);
  return ch >= 0xac00 && ch <= 0xd7a3 && (ch - 0xac00) % 28 !== 0 ? "을" : "를";
};
/** 결과가 탭에 들어가는지. 확인 필요는 기본 조건 충족 여부로 둘로 나눈다(판정은 그대로) */
function inTab(r: Result, tab: Tab): boolean {
  if (tab === "ALL") return true;
  if (tab === "BASIC_MET") return r.verdict === "NEEDS_CHECK" && !!r.basic_met;
  if (tab === "NEEDS_CHECK") return r.verdict === "NEEDS_CHECK" && !r.basic_met;
  return r.verdict === tab;
}

function CheckLine({ x, noticeId }: { x: CheckItem; noticeId: string }) {
  return (
    <li>
      {x.label && <span className="check-kind">{x.label}</span>}
      {isGarbled(x.text) ? <span className="muted">첨부 문서 글자가 깨져 문장을 옮기지 못했습니다. 근거 원문에서 확인하세요.</span> : x.text}
      {(x.user_value_hint || x.source_chunk_id) && (
        <div className="check-sub">
          {x.user_value_hint && <span title="내가 입력한 값입니다. 원문 문장과 비교해 보세요(자동 판정 아님)">{hintText(x.user_value_hint)}</span>}
          {x.source_chunk_id && (
            <Link href={`/notices/${encodeURIComponent(noticeId)}?tab=source&chunk=${encodeURIComponent(x.source_chunk_id)}`}>근거 원문 보기</Link>
          )}
        </div>
      )}
    </li>
  );
}

/** 판정을 가른 사유: 미충족 조건 → 모르는 조건 → 공고 단위 사유 순 */
function decisive(r: Result): string[] {
  const bad = r.conditions.filter((c) => c.status === "UNSATISFIED").map((c) => `${ATTR[c.attribute] ?? c.attribute}: ${condReason(c.reason)}`);
  const unknown = r.conditions.filter((c) => c.status === "UNKNOWN" && c.strength === "hard").map((c) => `${ATTR[c.attribute] ?? c.attribute}: ${condReason(c.reason)}`);
  // '검수 전' 사유는 거의 모든 공고에 붙어 결과 위에 한 번만 알린다(카드마다 반복하지 않음). 모르는 코드는 보이지 않는다
  const why = r.reasons.filter((x) => !REVIEW_PENDING_REASONS.has(x)).map(reasonLabel).filter(Boolean);
  return [...bad, ...unknown, ...why].slice(0, 3);
}

export default function FindPage() {
  const [form, setForm] = useState<ProfileForm>(EMPTY_PROFILE);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [includeClosed, setIncludeClosed] = useState(false);
  const [resp, setResp] = useState<Resp | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<{ code: "PII_BLOCKED" | "SERVICE_DEGRADED" | null; message: string }>({ code: null, message: "" });
  const [tab, setTab] = useState<Tab>("ALL");
  const [sort, setSortState] = useState<ResultSort>("relevance");
  const [page, setPageState] = useState(1);
  const [includeOther, setIncludeOther] = useState(false);
  const [condNote, setCondNote] = useState("");
  const [hasSavedCond, setHasSavedCond] = useState(false);
  const [formOpen, setFormOpen] = useState(true);
  const [indMode, setIndMode] = useState<IndMode>("strict");
  const [searchedForm, setSearchedForm] = useState<ProfileForm>(EMPTY_PROFILE); // 마지막으로 찾을 때 쓴 조건
  const [lastQuery, setLastQuery] = useState(""); // 마지막으로 찾은 검색어(추천 이유에 쓴다)
  const [keyQ, setKeyQ] = useState<Question | null>(null); // 하나만 더 답하면 '확인 필요'가 가장 많이 줄어드는 질문
  const [keyNote, setKeyNote] = useState(""); // 방금 답으로 얼마나 줄었는지
  const findSeq = useRef(0); // 늦게 온 질문이 새 결과에 붙지 않게
  const baseline = useVisitBaseline();
  // 공고 검색은 이 화면 하나로 합쳤다(2026-12-03 사용자 결정, 팀 검토 전): 내 조건 판정(match) / 전체 공고 둘러보기(all, ?view=all)
  const [view, setView] = useState<"match" | "all">("match");
  useEffect(() => {
    try {
      if (new URLSearchParams(window.location.search).get("view") === "all") setView("all");
    } catch {
      /* 주소를 못 읽으면 판정 보기 */
    }
  }, []);
  const switchView = (v: "match" | "all") => {
    setView(v);
    try {
      const u = new URL(window.location.href);
      u.searchParams.delete("page"); // 두 보기의 쪽 번호는 따로다
      if (v === "all") u.searchParams.set("view", "all");
      else u.searchParams.delete("view");
      window.history.replaceState(null, "", u.pathname + u.search + u.hash);
    } catch {
      /* 주소를 못 바꿔도 화면은 바꾼다 */
    }
  };

  // 판정 결과 쪽 번호 ↔ 주소 ?page=. 쪽을 넘기면 방문 기록에 쌓고, 뒤로 가기로 앞 쪽에 돌아온다
  const setPage = (p: number, push = true) => {
    setPageState(p);
    try {
      const url = window.location.pathname + withPage(window.location.search, p) + window.location.hash;
      if (url !== window.location.pathname + window.location.search + window.location.hash)
        window.history[push ? "pushState" : "replaceState"](null, "", url);
    } catch {
      /* 주소를 못 바꿔도 쪽은 바뀐다 */
    }
  };
  useEffect(() => {
    if (view !== "match") return;
    const onPop = () => setPageState(clampPage(new URLSearchParams(window.location.search).get("page")));
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [view]);
  const setSort = (v: ResultSort) => {
    setSortState(v);
    setPage(1, false);
  };

  useEffect(() => {
    const p = loadProfile();
    if (p) setForm(p);
    setHasSavedCond(loadCondition() != null);
    // 로그아웃하거나 다른 사용자로 바뀌면 화면에 남은 앞사람 조건과 결과도 비운다
    const reset = () => {
      setForm(EMPTY_PROFILE);
      setSearchedForm(EMPTY_PROFILE);
      setResp(null);
      findSeq.current++; // 앞사람 조건으로 부른 질문이 늦게 와도 붙지 않게
      setKeyQ(null);
      setKeyNote("");
    };
    window.addEventListener(PROFILE_CLEARED_EVENT, reset);
    return () => window.removeEventListener(PROFILE_CLEARED_EVENT, reset);
  }, []);

  // 로그인했고 이 탭·이 기기에 쓰던 조건이 없으면 계정에 저장한 조건(마이페이지)으로 채운다(2026-12-03 사용자 결정, 팀 검토 전)
  const { session } = useAuth();
  useEffect(() => {
    if (!session || loadProfile() || loadCondition()) return;
    let alive = true;
    apiFetch("/api/me/condition", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { form: Partial<ProfileForm> | null } | null) => {
        if (!alive || !d?.form || loadProfile()) return;
        setForm({ ...EMPTY_PROFILE, ...d.form });
        setCondNote("계정에 저장한 조건(마이페이지)을 불러왔습니다.");
      })
      .catch(() => {
        /* 계정 조건을 못 읽으면 빈 조건으로 둔다 */
      });
    return () => {
      alive = false;
    };
  }, [session]);

  // 저장 조건: 사용자 결정(2026-12-01, 팀 검토 전). 이 기기 브라우저(localStorage)에만 두고 서버로 보내지 않는다(Supabase 표 없음)
  function storeCondition() {
    const ok = saveCondition(form);
    if (ok) setHasSavedCond(true);
    setCondNote(ok ? "이 기기 브라우저에 조건을 저장했습니다." : "이 브라우저에서는 저장할 수 없습니다(사생활 보호 모드 등).");
  }
  function restoreCondition() {
    const c = loadCondition();
    if (!c) {
      setCondNote("저장된 조건이 없습니다.");
      return;
    }
    setForm(c.form);
    setCondNote(`${day(c.saved_at)}에 저장한 조건을 불러왔습니다.`);
  }
  function forgetCondition() {
    clearCondition();
    setHasSavedCond(false);
    setCondNote("저장한 조건을 지웠습니다.");
  }

  async function find(ev?: React.FormEvent, question: string = query, withOther: boolean = includeOther, mode: IndMode = indMode, cond: ProfileForm = form, asked?: number) {
    question = question ?? "";
    ev?.preventDefault();
    if (hasPII(query)) {
      setError({ code: "PII_BLOCKED", message: "" });
      return;
    }
    const seq = ++findSeq.current;
    setKeyQ(null);
    setKeyNote("");
    setRunning(true);
    setError({ code: null, message: "" });
    saveProfile(cond);
    setSearchedForm(cond);
    if (cond.sort_pref && RESULT_SORTS.some((o) => o.key === cond.sort_pref)) setSort(cond.sort_pref as ResultSort); // 조건에서 고른 보는 순서
    const scope = {
      profile: toApiProfile(cond),
      include_closed: includeClosed,
      source: source || null,
      include_other_regions: withOther,
      individual_filter: isIndividual(cond) && mode !== "off" ? mode : null,
    };
    const post = (path: string, body: object) => apiFetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    try {
      // full_list: 조건 미충족 공고도 목록 맨 뒤에(2026-12-17). 다른 지역은 예전처럼 빼고 '포함해서 보기'로 본다
      const r = await post("/api/eligibility", { ...scope, question, top: TOP, full_list: true });
      const d = await r.json().catch(() => null);
      if (!r.ok) {
        setResp(null);
        setError({ code: isOutage(r.status) ? "SERVICE_DEGRADED" : null, message: errorMessage(d, r.status) });
        return;
      }
      setResp(d as Resp);
      if (asked != null) setKeyNote(changedLine(asked, undecidedCount(d as Resp)));
      // 결과를 먼저 보이고 질문은 뒤에 붙인다. 못 받으면 질문만 없다
      void post("/api/eligibility/next-question", scope)
        .then((x) => (x.ok ? x.json() : null))
        .then((x) => findSeq.current === seq && setKeyQ(x?.question ?? null))
        .catch(() => undefined);
      setLastQuery(question);
      setTab("ALL");
      setPage(1, false);
      setFormOpen(false); // 결과를 보이게 조건 칸을 한 줄로 접는다(벤치마킹: 지원금AI의 '내 정보' 요약)
      setTimeout(() => document.getElementById("result-summary")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
    } catch {
      setError({ code: "SERVICE_DEGRADED", message: "" });
    } finally {
      setRunning(false);
    }
  }

  function answerKeyQuestion(patch: Partial<ProfileForm>) {
    const next = { ...form, ...patch };
    setForm(next);
    void find(undefined, lastQuery, includeOther, indMode, next, resp ? undecidedCount(resp) : undefined);
  }

  // 개인은 개인 창업자 공고만(2026-12-03 사용자 결정, 팀 검토 전): 서버가 판정 뒤, 50건으로 자르기 전에 거른다(판정은 그대로).
  const individual = isIndividual(searchedForm);
  const changeIndMode = (m: IndMode) => {
    setIndMode(m);
    void find(undefined, lastQuery, includeOther, m);
  };
  const shown = useMemo(() => {
    const rows = (resp?.results ?? []).filter((r) => inTab(r, tab));
    return sortResults(rows, sort);
  }, [resp, tab, sort]);
  const pages = pageCount(shown.length, PAGE_SIZE);
  const curPage = Math.min(page, pages);
  const paged = shown.slice((curPage - 1) * PAGE_SIZE, curPage * PAGE_SIZE);
  const goPage = (p: number) => {
    setPage(Math.min(Math.max(1, p), pages));
    document.getElementById("result-summary")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const listed = (v: Tab) => (resp?.results ?? []).filter((r) => inTab(r, v)).length;

  const viewSwitch = (
    <div className="row view-switch" role="tablist" aria-label="공고 찾기 방식">
      <button type="button" role="tab" aria-selected={view === "match"} className={view === "match" ? "on" : ""} onClick={() => switchView("match")}>
        내 조건으로 판정
      </button>
      <button type="button" role="tab" aria-selected={view === "all"} className={view === "all" ? "on" : ""} onClick={() => switchView("all")}>
        전체 공고 둘러보기
      </button>
    </div>
  );

  if (view === "all")
    return (
      <main>
        <header className="page-hero">
          <h1>모집 중인 지원사업 둘러보기</h1>
          <p className="lead">검색어·지역·마감일로 공고를 찾아보세요.</p>
        </header>
        {viewSwitch}
        <div className="muted" style={{ marginTop: 10 }}>판정 없이 모집 중 공고를 둘러봅니다. 신청할 수 있는지 보려면 &lsquo;내 조건으로 판정&rsquo;을 누르세요.</div>
        <NoticeBrowser />
      </main>
    );

  return (
    <main>
      <header className="page-hero">
        <h1>내 조건으로 공고 찾기</h1>
        <p className="lead">
          기업 조건을 넣으면 모집 중 공고마다 <strong>조건 충족 · 기본 조건 충족 · 기본 조건 확인 필요 · 조건 미충족</strong>으로 나누고, 판단 근거가 된 공고 원문을 보여 드립니다.
        </p>
      </header>
      {viewSwitch}
      <div className="muted" style={{ marginTop: 10 }}>
        결과는 참고용이며, 신청 가능 여부는 공고 원문과 주관 기관이 정합니다.{" "}
        <AskButton className="link">각이에게 묻기</AskButton>
      </div>

      <DeadlineReminder />

      {/* '입찰공고(준비 중)' 탭은 누를 수 없는데 기능처럼 보여 뺐다(2026-12-15). 나라장터를 다시 싣게 되면 탭을 되살린다 */}

      {!formOpen && (
        <section className="panel profile-summary" id="profile-form">
          <div>
            <span className="muted">내 조건</span> <strong>{profileSummary(form, resp?.region_filter?.user_sido_label)}</strong>
            {query.trim() && <span className="muted"> · 검색어 &lsquo;{query.trim()}&rsquo;</span>}
          </div>
          <button type="button" onClick={() => setFormOpen(true)}>
            조건 수정
          </button>
        </section>
      )}
      <form className="panel profile-form" id="profile-form-full" onSubmit={find} hidden={!formOpen}>
        <div className="card-head">
          <div>
            <h2>내 기업 조건</h2>
            <p className="form-sub">비워 둔 칸은 &lsquo;모름&rsquo;으로 봅니다. 조건은 서버에 저장하지 않습니다.</p>
          </div>
          <span className="form-tools">
            {hasSavedCond && (
              <button type="button" className="tool" onClick={restoreCondition} title="이 기기에 저장한 조건을 불러옵니다">
                저장한 조건 불러오기
              </button>
            )}
            <button type="button" className="tool" onClick={storeCondition} title="이 기기에만 저장합니다">
              이 기기에 저장
            </button>
            {hasSavedCond && (
              <button type="button" className="tool" onClick={forgetCondition}>
                저장 지우기
              </button>
            )}
            <button type="button" className="tool" onClick={() => setForm(EMPTY_PROFILE)}>
              비우기
            </button>
          </span>
        </div>
        {condNote && (
          <div className="muted" role="status">
            {condNote}
          </div>
        )}
        <div className="form-split">
          <div className="form-main">
            <ProfileFields form={form} onChange={setForm} />
            <details className="more-fields q-more search-more" open={!!(query.trim() || source || includeClosed) || undefined}>
              <summary>
                <span>검색어·출처로 좁히기</span>
                <span className="muted">{query.trim() ? `검색어 '${query.trim()}'` : "선택"}</span>
              </summary>
              <div className="grid">
                <label>
                  검색어(공고명·내용)
                  <input id="query-input" aria-label="검색어(공고명·내용)" value={query} onChange={(e) => setQuery(e.target.value)} maxLength={500} placeholder="비우면 판정만" />
                </label>
                <label>
                  출처
                  <select aria-label="출처" value={source} onChange={(e) => setSource(e.target.value)}>
                    <option value="">전체</option>
                    <option value="BIZINFO">기업마당</option>
                    <option value="KSTARTUP">K-Startup</option>
                    <option value="SMES24">중소벤처24</option>
                  </select>
                </label>
                <label className="check" htmlFor="find-include-closed">
                  <input id="find-include-closed" type="checkbox" checked={includeClosed} onChange={(e) => setIncludeClosed(e.target.checked)} /> 마감 공고 포함
                </label>
              </div>
              <div className="row quick-chips" aria-label="빠른 검색어">
                <span className="muted">빠른 검색어</span>
                {QUICK.map((k) => (
                  <button
                    key={k}
                    type="button"
                    className={`chip${query.trim() === k ? " on" : ""}`}
                    disabled={running}
                    onClick={() => {
                      const next = query.trim() === k ? "" : k;
                      setQuery(next);
                      void find(undefined, next);
                    }}
                  >
                    {k}
                  </button>
                ))}
              </div>
            </details>
          </div>
          <ProfileMeter form={form}>
            <button className="primary meter-submit" disabled={running}>
              {running ? "판정 중…" : "맞는 공고 찾기"}
            </button>
            <p className="meter-note">사업자번호·주민번호·연락처는 넣지 마세요.</p>
          </ProfileMeter>
        </div>
      </form>

      {error.code === "PII_BLOCKED" && (
        <StatusScreen
          code="PII_BLOCKED"
          action={
            <StatusActions
              items={[
                {
                  label: "범주로 입력",
                  onClick: () => {
                    const el = document.getElementById("query-input") as HTMLInputElement | null;
                    el?.focus();
                    el?.select();
                  },
                },
                { label: "돌아가기", onClick: () => setError({ code: null, message: "" }) },
              ]}
            />
          }
        />
      )}
      {error.code === "SERVICE_DEGRADED" && (
        <StatusScreen code="SERVICE_DEGRADED" action={<StatusActions items={[{ label: "다시 시도", onClick: () => void find() }]} />} />
      )}
      {!error.code && error.message && <div className="banner">{error.message}</div>}

      {resp && (
        <section className="panel result-summary" id="result-summary">
          <div className="stat-row">
            <div className="stat main">
              <span className="stat-num">{((resp.counts.ELIGIBLE ?? 0) + (resp.counts.NEEDS_CHECK ?? 0)).toLocaleString()}건</span>
              <span className="stat-label">내 조건으로 신청을 검토할 공고</span>
            </div>
            <div className="stat">
              <span className="stat-num ok">{(resp.counts.ELIGIBLE ?? 0).toLocaleString()}</span>
              <span className="stat-label">✓ 조건 충족</span>
            </div>
            {(resp.basic_met_count ?? 0) > 0 && (
              <div className="stat">
                <span className="stat-num ok">{resp.basic_met_count?.toLocaleString()}</span>
                <span className="stat-label">◐ 기본 조건 충족</span>
              </div>
            )}
            <div className="stat">
              <span className="stat-num warn">{undecidedCount(resp).toLocaleString()}</span>
              <span className="stat-label">? 기본 조건 확인 필요</span>
            </div>
            <div className="stat">
              <span className="stat-num">
                {resp.results.filter((r) => r.verdict !== "NOT_ELIGIBLE" && (() => { const d = daysLeft(r.deadline, r.d_day); return d != null && d >= 0 && d <= 7; })()).length}
              </span>
              <span className="stat-label">이번 주 마감(목록 중)</span>
            </div>
          </div>
          <div className="muted">
            모집 중 공고 {resp.evaluated.toLocaleString()}건을 판정했습니다{resp.individual_filter ? "(개인 신청 기준)" : ""}
            {(resp.counts.NOT_ELIGIBLE ?? 0) > 0
              ? ` · ${VERDICT_MARK.NOT_ELIGIBLE} ${(resp.counts.NOT_ELIGIBLE ?? 0).toLocaleString()}건`
              : ""}
            .{" "}
            {resp.results.length
              ? resp.results.length >= TOP
                ? `관련도가 높은 ${TOP}건만 보입니다. 검색어를 넣으면 좁혀집니다.`
                : `관련도순으로 ${resp.results.length.toLocaleString()}건을 보입니다(조건 미충족은 맨 뒤).`
              : "보여 드릴 공고가 없습니다. 아래 안내를 보세요."}
          </div>
          {keyNote && (
            <p className="key-note" role="status">
              {keyNote}
            </p>
          )}
          {keyQ && <KeyQuestion key={`${keyQ.field}-${searchedForm.region}`} question={keyQ} region={searchedForm.region} disabled={running} onAnswer={answerKeyQuestion} />}
          {(() => {
            // 결과 위 안내를 한 상자에 모은다(2026-12-15): 수집 시점 · 검수 전 · 다른 지역 제외
            const open = resp.results.filter((r) => r.verdict !== "NOT_ELIGIBLE");
            const pending = open.filter((r) => r.reasons.some((x) => REVIEW_PENDING_REASONS.has(x))).length;
            const other = !includeOther ? resp.excluded_other_region ?? 0 : 0;
            if (!pending && !other && !resp.meta?.stale) return null;
            return (
              <ul className="result-notes" role="status">
                {pending > 0 && (
                  <li>
                    {pending === open.length ? "보이는 공고는 모두" : `보이는 공고 중 ${pending}건은`} 자격 요건을 아직 검수하지 않아 &lsquo;확인 필요&rsquo;입니다. 카드의
                    확인할 항목을 원문과 맞춰 보세요.
                  </li>
                )}
                {other > 0 && (
                  <li>
                    다른 지역 공고 {other.toLocaleString()}건은 뺐습니다.{" "}
                    <button
                      type="button"
                      className="link"
                      disabled={running}
                      onClick={() => {
                        setIncludeOther(true);
                        void find(undefined, query, true);
                      }}
                    >
                      포함해서 보기
                    </button>
                  </li>
                )}
                {resp.meta?.stale && <li className="stale-note">{staleText(resp.meta.data_as_of)}</li>}
              </ul>
            );
          })()}
          {includeOther && (
            <div className="muted">
              다른 지역 공고도 함께 보고 있습니다.{" "}
              <button
                type="button"
                className="link"
                disabled={running}
                onClick={() => {
                  setIncludeOther(false);
                  void find(undefined, query, false);
                }}
              >
                내 지역만 보기
              </button>
            </div>
          )}
          {individual && (
            <div className="row" style={{ marginTop: 4 }} role="radiogroup" aria-label="개인 신청 공고 거르기">
              <span className="muted">개인(예비창업자)</span>
              {IND_MODES.map((m) => (
                <button key={m.key} type="button" role="radio" aria-checked={indMode === m.key} className={indMode === m.key ? "primary" : ""}
                  disabled={running} onClick={() => changeIndMode(m.key)}>
                  {m.label}
                </button>
              ))}
              {resp.individual_filter && resp.individual_filter.excluded > 0 && (
                <span className="muted">
                  {resp.individual_filter.mode === "strict"
                    ? `개인 신청이 확인되지 않은 ${resp.individual_filter.excluded.toLocaleString()}건을 뺐습니다(기업 대상이거나 원문에서 확인 필요).`
                    : `기업만 신청할 수 있는 ${resp.individual_filter.excluded.toLocaleString()}건을 뺐습니다.`}
                </span>
              )}
            </div>
          )}
          <div className="row result-bar">
            <div className="row result-tabs" role="tablist" aria-label="판정 결과">
              {/* ◐ 탭은 해당 공고가 없으면 숨긴다(사람 검수 공고가 적을 때 늘 0건, 2026-12-17) */}
              {TABS.filter((t) => t.key !== "BASIC_MET" || listed("BASIC_MET") > 0).map((t) => (
                <button key={t.key} type="button" role="tab" aria-selected={tab === t.key} className={`tab ${tab === t.key ? "on" : ""}`} onClick={() => { setTab(t.key); setPage(1, false); }}>
                  <span className="tab-long">{t.label}</span>
                  <span className="tab-short" aria-hidden="true">
                    {t.short}
                  </span>{" "}
                  {listed(t.key)}
                </button>
              ))}
            </div>
            <label className="check result-sort">
              정렬
              <select aria-label="결과 정렬" value={sort} onChange={(e) => setSort(e.target.value as ResultSort)}>
                {RESULT_SORTS.map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {tab === "NEEDS_CHECK" && (resp.missing_inputs ?? []).some((m) => MISSING_LABEL[m.field]) && (
            <div className="missing-inputs">
              <strong>내 조건이 비어 있어서 확인하지 못한 공고가 많아요</strong>
              <ul>
                {(resp.missing_inputs ?? [])
                  .filter((m) => MISSING_LABEL[m.field])
                  .slice(0, 4)
                  .map((m) => (
                    <li key={m.field}>
                      <b>{MISSING_LABEL[m.field]}</b>
                      {objParticle(MISSING_LABEL[m.field])} 넣으면 공고 {m.notices.toLocaleString()}건의 조건을 더 확인할 수 있어요
                    </li>
                  ))}
              </ul>
              <button
                type="button"
                className="btn soft"
                onClick={() => {
                  setFormOpen(true);
                  setTimeout(() => document.getElementById("profile-form-full")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
                }}
              >
                조건 더 넣기
              </button>
            </div>
          )}
        </section>
      )}

      {/* 검토할 공고가 없을 때(조건 미충족만 있어도) 조건을 풀어 볼 안내 */}
      {resp && !resp.results.some((r) => r.verdict !== "NOT_ELIGIBLE") && (
        <StatusScreen
          code={resp.reason_codes?.includes("NO_TOPIC_MATCH") ? "NO_TOPIC_MATCH" : "NO_MATCH"}
          detail={`찾아본 범위: 공고 ${resp.searched?.notices.toLocaleString() ?? resp.evaluated.toLocaleString()}건 · 출처 ${resp.searched?.source === "ALL" ? "전체" : (SOURCE[resp.searched?.source ?? ""] ?? "전체")} · 마감 공고 ${resp.searched?.include_closed ? "포함" : "제외"}`}
          action={
            <>
              <StatusActions
                items={[
                  resp.reason_codes?.includes("NO_TOPIC_MATCH")
                    ? {
                        label: "검색어 비우고 다시 찾기",
                        disabled: running,
                        onClick: () => {
                          setQuery("");
                          void find(undefined, "");
                        },
                      }
                    : { label: "조건 수정", onClick: () => { setFormOpen(true); setTimeout(() => document.getElementById("profile-form-full")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50); } },
                  { label: "전체 공고 보기", onClick: () => switchView("all") },
                ]}
              />
              {resp.relax_hints?.length ? (
                <ul className="why">
                  {resp.relax_hints.map((h) => (
                    <li key={h.field}>
                      {h.field === "individual_filter" ? (
                        <button type="button" className="link" disabled={running} onClick={() => changeIndMode("loose")}>
                          {h.label}
                        </button>
                      ) : (
                        h.label
                      )}
                      : 후보 {h.candidates.toLocaleString()}건
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="muted">조건 하나를 풀어도 후보가 생기지 않습니다. 검색어를 바꿔 보세요.</div>
              )}
            </>
          }
        />
      )}

      <div className="notice-list" id="notice-list">
        {paged.map((r) => {
          const c = r.conditions;
          const sat = c.filter((x) => x.status === "SATISFIED").length;
          const bad = c.filter((x) => x.status === "UNSATISFIED").length;
          const unk = c.filter((x) => x.status === "UNKNOWN").length;
          const href = (t: string) => `/notices/${encodeURIComponent(r.notice_id)}?tab=${t}`;
          const title = r.title || "제목 없는 공고";
          const checklist = (r.checklist ?? []).filter((x) => x && x.text);
          const basicMet = r.verdict === "NEEDS_CHECK" && !!r.basic_met;
          const individual = basicMet ? (r.individual_conditions ?? []).filter(Boolean) : [];
          return (
            <section className={`panel notice-card v-${r.verdict}`} key={r.notice_id}>
              <div className="card-verdict">
                <span className={`badge stamp ${verdictView(r.verdict, r.basic_met).key}`}>{verdictView(r.verdict, r.basic_met).mark}</span>
                <ProvisionalTag on={r.provisional} structureOk={r.structure_ok} />
                {r.deadline ? <DdayBadge deadline={r.deadline} dDay={r.d_day} /> : <span className="dday later">상시·미정</span>}
              </div>
              <div className="card-head">
                <h2>
                  <Link href={href("source")} title={`공고 번호 ${r.notice_id}`}>
                    {title}
                  </Link>{" "}
                  {isNewSince(baseline, r.published_at, r.application_start, r.fetched_at) && <NewBadge />}
                </h2>
                <span className="row" style={{ marginTop: 0 }}>
                  <SaveStar compact notice={{ notice_id: r.notice_id, title, deadline: r.deadline, source: r.source, detail_url: r.detail_url }} />
                </span>
              </div>
              <div className="meta">
                {r.organization ? `${r.organization} · ` : ""}
                {(r.region_label ?? r.region) ? `지역 ${r.region_label ?? r.region} · ` : ""}출처 {SOURCE[r.source ?? ""] ?? r.source ?? "미상"}{r.deadline ? ` · 마감 ${r.deadline}` : ""}
                {amountLabel(r.support_amount_max) ? (
                  <span className="amount-tag" title="공고 지원 내용 글에서 읽은 최대 금액(어림값)">
                    {" · "}
                    {amountLabel(r.support_amount_max)}
                  </span>
                ) : null}
                {r.detail_url && (
                  <>
                    {" · "}
                    <a href={safeUrl(r.detail_url)} target="_blank" rel="noreferrer">
                      원본 사이트
                    </a>
                  </>
                )}
              </div>
              <PastYearNote title={title} deadline={r.deadline} />
              {r.maybe_other_region && <MaybeRegionNote sido={r.maybe_other_region} />}
              {basicMet && (
                <div className="checklist individual">
                  <strong>
                    {individual.length > 0
                      ? `기본 조건은 모두 충족해요. 아래 개별 조건 ${individual.length}개를 직접 확인하세요`
                      : "기본 조건은 모두 충족해요. 남은 개별 조건은 공고 원문에서 확인하세요"}
                  </strong>
                  {individual.length > 0 && (
                    <ul>
                      {individual.map((t, i) => (
                        <li key={i}>{t}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
              {(() => {
                // 내 지역으로 거른 결과에서는 '○○ 대상'이 모든 카드에 똑같이 붙어 뺀다(2026-12-15)
                const parts = reasonParts(r, { userSido: resp?.region_filter?.user_sido_label, query: lastQuery }).filter((x) => includeOther || !x.endsWith("대상(구·군 범위는 원문 확인)"));
                return parts.length ? (
                  <div className="reason-line">
                    <span className="reason-tag">추천 이유</span> {parts.join(" · ")}
                  </div>
                ) : null;
              })()}
              {c.length > 1 && (
                <div className="muted">
                  조건 {c.length}개: ✓ 충족 {sat} · ✕ 미충족 {bad} · ? 모름 {unk}
                </div>
              )}
              {decisive(r).length > 0 && (
                <ul className="why">
                  {decisive(r).map((x, i) => (
                    <li key={i}>{x}</li>
                  ))}
                </ul>
              )}
              {r.verdict === "NEEDS_CHECK" && checklist.length > 0 && (
                <div className="checklist">
                  <strong>원문에서 직접 확인할 항목 {checklist.length}개</strong>
                  <ul>
                    {checklist.slice(0, CHECK_SHOWN).map((x, i) => (
                      <CheckLine key={i} x={x} noticeId={r.notice_id} />
                    ))}
                  </ul>
                  {checklist.length > CHECK_SHOWN && (
                    <details className="more">
                      <summary>나머지 {checklist.length - CHECK_SHOWN}개 더 보기</summary>
                      <ul>
                        {checklist.slice(CHECK_SHOWN).map((x, i) => (
                          <CheckLine key={i} x={x} noticeId={r.notice_id} />
                        ))}
                      </ul>
                    </details>
                  )}
                </div>
              )}
              {/* 큰 버튼은 공고 상세·질문 둘만, 나머지는 작은 링크로(2026-12-15 화면 정리). 신청서 만들기는 2026-12-08 사용자 결정대로 계속 보인다 */}
              <div className="row card-actions">
                <Link href={href("source")} className="btn">
                  공고 상세
                </Link>
                <AskButton noticeId={r.notice_id} title={title} className="btn soft" />
                <span className="card-sublinks">
                  <Link href={href("verify")}>조건별 검증</Link> · <Link href={href("reasoning")}>판정 과정</Link> ·{" "}
                  <Link href={`/apply/${encodeURIComponent(r.notice_id)}`}>신청서 만들기</Link>
                </span>
              </div>
            </section>
          );
        })}
      </div>
      {resp && shown.length > 0 && (
        <>
          <div className="muted pager-note">
            {shown.length.toLocaleString()}건 중 {((curPage - 1) * PAGE_SIZE + 1).toLocaleString()}–{Math.min(curPage * PAGE_SIZE, shown.length).toLocaleString()}번째
          </div>
          <Pager page={curPage} pages={pages} onChange={goPage} label="판정 결과 쪽 이동" />
        </>
      )}
      <ScrollTopButton />
    </main>
  );
}
