"use client";
// SCR-01 전체 공고 목록: 검색어·출처·지역·마감 임박·마감 포함 필터, 정렬 7가지(lib/noticeQuery.ts SORTS = 백엔드 sort 키)와 페이지 번호.
// 판정은 하지 않는다(판정은 상세 화면이나 홈에서). 필터·정렬·쪽은 주소 쿼리(?q=&sort=&page= …)와 맞춘다: 쪽을 넘기면 방문 기록에 쌓여
// 뒤로 가기로 앞 쪽에 돌아오고, 필터를 바꾸면 기록을 덮어쓴다(2026-12-14).
// 공고 찾기(/)의 '전체 공고' 보기로 들어간다. 관심 공고·알림 설정은 마이페이지(/my)로 옮겼다(2026-12-03 사용자 결정, 팀 검토 전).
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import AskButton from "@/components/AskButton";
import { DdayBadge, NewBadge, PastYearNote, SaveStar } from "@/components/NoticeBits";
import ErrorBanner from "@/components/ErrorBanner";
import Pager from "@/components/Pager";
import RegionSelect from "@/components/RegionSelect";
import { apiFetch } from "@/lib/auth";
import { caughtMessage, day, daysLeft, errorMessage, safeUrl, SOURCE } from "@/lib/labels";
import { isNewSince, useVisitBaseline } from "@/lib/local";
import { amountLabel, EMPTY_DRAFT, listQueryString, parseListQuery, SORTS, type Draft, type Filter, type Sort } from "@/lib/noticeQuery";
import { pageCount } from "@/lib/paging";

type NoticeSummary = {
  notice_id: string;
  source_system: string;
  title: string;
  organization: string | null;
  category: string | null;
  deadline: string | null;
  is_open: boolean;
  detail_url: string | null;
  fetched_at: string | null;
  // 백엔드가 붙이면 보인다
  published_at?: string | null;
  region?: string | null;
  region_label?: string | null;
  d_day?: number | null;
  related_group_id?: string | null;
  support_amount_max?: number | null;
};
type ListResp = { items: NoticeSummary[]; page: number; size: number; total: number };

const SIZE = 20;
const SOON_DAYS = 7;
const QUICK = ["창업", "자금", "R&D", "수출", "마케팅", "시제품", "인력", "교육"]; // 빠른 검색어(공고 찾기와 같다)

export default function NoticeBrowser() {
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [filter, setFilter] = useState<Filter>({ ...EMPTY_DRAFT, page: 1 });
  const [resp, setResp] = useState<ListResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [tries, setTries] = useState(0);
  const baseline = useVisitBaseline();
  // 홈 화면 숫자를 누르고 들어오면 주소의 필터로 시작한다(2026-12-08). 주소: ?q= · source=BIZINFO|KSTARTUP|SMES24 · region= · soon=1 · closed=1 · sort= · page=
  // 주소를 읽은 뒤에 처음 불러온다(필터 없는 목록을 한 번 더 부르지 않게)
  const [ready, setReady] = useState(false);
  const pushNext = useRef(false); // 다음 주소 반영을 방문 기록에 쌓을지(쪽 넘김) 덮어쓸지(필터)
  useEffect(() => {
    const fromUrl = () => {
      try {
        const f = parseListQuery(window.location.search);
        const { page: _page, ...d } = f;
        void _page;
        setDraft(d);
        setFilter(f);
      } catch {
        /* 주소를 못 읽으면 기본 필터 */
      }
    };
    fromUrl();
    setReady(true);
    window.addEventListener("popstate", fromUrl); // 뒤로·앞으로 가기
    return () => window.removeEventListener("popstate", fromUrl);
  }, []);

  // 필터·쪽 → 주소. 같으면 건드리지 않는다(뒤로 가기로 읽은 주소를 다시 쌓지 않게)
  useEffect(() => {
    if (!ready) return;
    try {
      const next = listQueryString(filter, window.location.search);
      if (next === window.location.search) return;
      const url = window.location.pathname + next + window.location.hash;
      if (pushNext.current) window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
    } catch {
      /* 주소를 못 바꿔도 목록은 보인다 */
    } finally {
      pushNext.current = false;
    }
  }, [filter, ready]);

  const load = useCallback(async (f: Filter, signal: AbortSignal) => {
    setLoading(true);
    setError("");
    const qs = new URLSearchParams({ page: String(f.page), size: String(SIZE), sort: f.sort });
    if (f.q.trim()) qs.set("q", f.q.trim());
    if (f.source) qs.set("source", f.source);
    if (f.include_closed) qs.set("include_closed", "true");
    if (f.region) qs.set("region", f.region);
    if (f.soon) qs.set("deadline_within_days", String(SOON_DAYS));
    try {
      const r = await apiFetch(`/api/notices?${qs}`, { signal });
      const d = await r.json().catch(() => null);
      if (!r.ok) {
        setResp(null);
        setError(errorMessage(d, r.status));
      } else setResp(d as ListResp);
    } catch (e) {
      if (!signal.aborted) {
        setResp(null);
        setError(caughtMessage(e));
      }
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!ready) return;
    const ctl = new AbortController();
    load(filter, ctl.signal);
    return () => ctl.abort();
  }, [filter, load, ready, tries]);

  // 정렬·쪽은 서버가 한다. 마감 임박은 옛 백엔드 대비로 이 쪽 안에서도 한 번 더 거른다
  const items = useMemo(() => {
    const rows = resp?.items ?? [];
    if (!filter.soon) return rows;
    return rows.filter((n) => {
      const d = daysLeft(n.deadline, n.d_day);
      return d != null && d >= 0 && d <= SOON_DAYS;
    });
  }, [resp, filter.soon]);

  const pages = resp ? pageCount(resp.total, resp.size || SIZE) : 1;
  const go = (page: number) => {
    pushNext.current = true;
    setFilter((f) => ({ ...f, page: Math.min(Math.max(1, page), pages) }));
    document.getElementById("notice-browser-top")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  // 주소의 page가 마지막 쪽보다 크면(공고가 줄었거나 손으로 고친 주소) 마지막 쪽으로
  useEffect(() => {
    if (resp && resp.total > 0 && filter.page > pages) setFilter((f) => ({ ...f, page: pages }));
  }, [resp, pages, filter.page]);

  return (
    <>
      <form
        id="notice-browser-top"
        className="panel"
        onSubmit={(e) => {
          e.preventDefault();
          setFilter({ ...draft, page: 1 });
        }}
      >
        <div className="grid">
          <label>
            검색어
            <input value={draft.q} onChange={(e) => setDraft((d) => ({ ...d, q: e.target.value }))} maxLength={100} placeholder="예: 창업, 수출, 서울" />
          </label>
          <label>
            출처
            <select value={draft.source} onChange={(e) => setDraft((d) => ({ ...d, source: e.target.value }))}>
              <option value="">전체</option>
              <option value="KSTARTUP">K-Startup</option>
              <option value="BIZINFO">기업마당</option>
              <option value="SMES24">중소벤처24</option>
            </select>
          </label>
          <RegionSelect label="지역" emptyLabel="전체" value={draft.region} onChange={(e) => setDraft((d) => ({ ...d, region: e.target.value }))} />
          <label>
            정렬
            <select
              value={draft.sort}
              onChange={(e) => {
                // 정렬은 고르는 즉시 적용한다(검색 버튼 없이). 나머지 필터는 지금 적용된 값을 지킨다
                const sort = e.target.value as Sort;
                setDraft((d) => ({ ...d, sort }));
                setFilter((f) => ({ ...f, sort, page: 1 }));
              }}
            >
              {SORTS.map((o) => (
                <option key={o.key} value={o.key}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="row quick-chips" aria-label="빠른 검색어">
          <span className="muted">빠른 검색어</span>
          {QUICK.map((k) => (
            <button
              key={k}
              type="button"
              className={`chip${filter.q === k ? " on" : ""}`}
              onClick={() => {
                const q = filter.q === k ? "" : k;
                setDraft((d) => ({ ...d, q }));
                setFilter((f) => ({ ...f, ...draft, q, page: 1 }));
              }}
            >
              {k}
            </button>
          ))}
        </div>
        <div className="row">
          <label className="check" htmlFor="list-soon">
            <input id="list-soon" type="checkbox" checked={draft.soon} onChange={(e) => setDraft((d) => ({ ...d, soon: e.target.checked }))} /> 마감 임박({SOON_DAYS}일 이내)
          </label>
          <label className="check" htmlFor="list-closed">
            <input id="list-closed" type="checkbox" checked={draft.include_closed} onChange={(e) => setDraft((d) => ({ ...d, include_closed: e.target.checked }))} /> 마감 공고 포함
          </label>
        </div>
        <div className="row">
          <button className="primary" disabled={loading}>
            {loading ? "찾는 중…" : "검색"}
          </button>
          <button
            type="button"
            className="link"
            onClick={() => {
              setDraft(EMPTY_DRAFT);
              setFilter({ ...EMPTY_DRAFT, page: 1 });
            }}
          >
            필터 초기화
          </button>
        </div>
        <div className="muted sort-note">
          {filter.sort === "relevance" && !filter.q.trim() ? "관련도순은 검색어가 있을 때만 적용됩니다. 지금은 마감 임박순입니다." : null}
          {filter.sort === "amount" ? "지원 금액은 공고의 지원 내용 글에서 읽은 최대 금액(어림값)입니다. 금액을 못 읽은 공고는 뒤에 둡니다." : null}
        </div>
      </form>

      {error && <ErrorBanner busy={loading} onRetry={() => setTries((n) => n + 1)}>{error}</ErrorBanner>}
      {resp && resp.total > 0 && (
        <div className="list-count" role="status">
          <strong>{resp.total.toLocaleString()}건</strong>
          <span className="muted">
            {resp.page}/{pages}쪽
          </span>
        </div>
      )}
      {resp && items.length === 0 && (
        <div className="panel muted">조건에 맞는 공고가 없습니다. 검색어를 줄이거나 지역·마감 임박 필터를 풀거나 마감 공고 포함을 켜 보세요.</div>
      )}

      <div className="notice-list">
        {items.map((n) => (
          <section className="panel notice-card" key={n.notice_id}>
            <div className="card-head">
              <h2>
                <Link href={`/notices/${encodeURIComponent(n.notice_id)}`} title={`공고 번호 ${n.notice_id}`}>
                  {n.title}
                </Link>{" "}
                {isNewSince(baseline, n.published_at, n.fetched_at) && <NewBadge />}
              </h2>
              <span className="row" style={{ marginTop: 0 }}>
                {/* 목록은 거의 모집 중이라 '모집 중'은 빼고 마감만 표시한다(2026-12-15) */}
                {n.is_open ? n.deadline ? <DdayBadge deadline={n.deadline} dDay={n.d_day} /> : <span className="dday later">상시·미정</span> : <span className="badge UNSATISFIED">마감</span>}
                <SaveStar
                  compact
                  notice={{ notice_id: n.notice_id, title: n.title, deadline: n.deadline, source: n.source_system, organization: n.organization, detail_url: n.detail_url }}
                />
              </span>
            </div>
            <div className="meta">
              {n.organization ?? "주관 기관 원문 확인"}
              {n.category ? ` · ${n.category}` : ""}
              {(n.region_label ?? n.region) ? ` · 지역 ${n.region_label ?? n.region}` : ""} · 마감 {n.deadline ?? "상시·미정"}
              {amountLabel(n.support_amount_max) ? (
                <span className="amount-tag" title="공고 지원 내용 글에서 읽은 최대 금액(어림값)">
                  {" · "}
                  {amountLabel(n.support_amount_max)}
                </span>
              ) : null}
              <br />
              출처 {SOURCE[n.source_system] ?? n.source_system}
              {n.detail_url ? (
                <>
                  {" · "}
                  <a href={safeUrl(n.detail_url)} target="_blank" rel="noreferrer">
                    공고 원문
                  </a>
                </>
              ) : null}
            </div>
            {n.is_open && <PastYearNote title={n.title} deadline={n.deadline} />}
            <div className="row card-actions">
              <Link href={`/notices/${encodeURIComponent(n.notice_id)}`} className="btn">
                공고 상세
              </Link>
              <AskButton noticeId={n.notice_id} title={n.title} className="btn soft" />
            </div>
          </section>
        ))}
      </div>

      {resp && <Pager page={Math.min(filter.page, pages)} pages={pages} onChange={go} disabled={loading} label="공고 목록 쪽 이동" />}
    </>
  );
}
