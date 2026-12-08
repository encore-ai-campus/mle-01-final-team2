"use client";
// SCR-01 전체 공고 목록: 검색어·출처·지역·마감 임박·마감 포함 필터, 정렬(마감순·최신순·관련순)과 페이지. 판정은 하지 않는다(판정은 상세 화면이나 홈에서).
// 지역·마감 임박·정렬 파라미터(region, deadline_within_days, sort)는 백엔드가 받기 전에도 보내도 해가 없다(모르는 파라미터는 무시된다).
// 공고 찾기(/)의 '전체 공고' 보기로 들어간다. 관심 공고·알림 설정은 마이페이지(/my)로 옮겼다(2026-12-03 사용자 결정, 팀 검토 전).
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import AskButton from "@/components/AskButton";
import { DdayBadge, NewBadge, SaveStar } from "@/components/NoticeBits";
import RegionSelect from "@/components/RegionSelect";
import { apiFetch } from "@/lib/auth";
import { day, daysLeft, errorMessage, safeUrl, SOURCE } from "@/lib/labels";
import { isNewSince, useVisitBaseline } from "@/lib/local";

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
};
type ListResp = { items: NoticeSummary[]; page: number; size: number; total: number };
type Sort = "deadline" | "latest" | "relevance";
type Draft = { q: string; source: string; include_closed: boolean; region: string; soon: boolean; sort: Sort };
type Filter = Draft & { page: number };

const SIZE = 20;
const SOON_DAYS = 7;
const QUICK = ["창업", "자금", "R&D", "수출", "마케팅", "시제품", "인력", "교육"]; // 빠른 검색어(공고 찾기와 같다)
const EMPTY_DRAFT: Draft = { q: "", source: "", include_closed: false, region: "", soon: false, sort: "deadline" };

export default function NoticeBrowser() {
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [filter, setFilter] = useState<Filter>({ ...EMPTY_DRAFT, page: 1 });
  const [resp, setResp] = useState<ListResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const baseline = useVisitBaseline();
  // 홈 화면 숫자를 누르고 들어오면 주소의 필터로 시작한다(2026-12-08): ?source=BIZINFO|KSTARTUP · soon=1 · closed=1 · sort=deadline|latest|relevance
  // 주소를 읽은 뒤에 처음 불러온다(필터 없는 목록을 한 번 더 부르지 않게)
  const [ready, setReady] = useState(false);
  useEffect(() => {
    try {
      const sp = new URLSearchParams(window.location.search);
      const src = sp.get("source");
      const sort = sp.get("sort");
      const init: Draft = {
        ...EMPTY_DRAFT,
        source: src === "BIZINFO" || src === "KSTARTUP" ? src : "",
        soon: sp.get("soon") === "1",
        include_closed: sp.get("closed") === "1",
        sort: sort === "latest" || sort === "relevance" || sort === "deadline" ? sort : EMPTY_DRAFT.sort,
      };
      setDraft(init);
      setFilter({ ...init, page: 1 });
    } catch {
      /* 주소를 못 읽으면 기본 필터 */
    }
    setReady(true);
  }, []);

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
      if ((e as Error).name !== "AbortError") setError("API 서버에 닿지 않습니다.");
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!ready) return;
    const ctl = new AbortController();
    load(filter, ctl.signal);
    return () => ctl.abort();
  }, [filter, load, ready]);

  // 백엔드가 아직 마감 임박·정렬을 모르면 이 쪽 안에서라도 맞춘다(쪽 사이 순서는 서버 기준)
  const items = useMemo(() => {
    let rows = resp?.items ?? [];
    if (filter.soon) rows = rows.filter((n) => {
      const d = daysLeft(n.deadline, n.d_day);
      return d != null && d >= 0 && d <= SOON_DAYS;
    });
    if (filter.sort === "deadline")
      rows = [...rows].sort((a, b) => (daysLeft(a.deadline, a.d_day) ?? 1e9) - (daysLeft(b.deadline, b.d_day) ?? 1e9));
    return rows;
  }, [resp, filter.soon, filter.sort]);


  const pages = resp ? Math.max(1, Math.ceil(resp.total / (resp.size || SIZE))) : 1;
  const go = (page: number) => {
    setFilter((f) => ({ ...f, page }));
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  return (
    <>
      <form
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
            </select>
          </label>
          <RegionSelect label="지역" emptyLabel="전체" value={draft.region} onChange={(e) => setDraft((d) => ({ ...d, region: e.target.value }))} />
          <label>
            정렬
            <select value={draft.sort} onChange={(e) => setDraft((d) => ({ ...d, sort: e.target.value as Sort }))}>
              <option value="deadline">마감순</option>
              <option value="latest">최신순</option>
              <option value="relevance">관련순(검색어)</option>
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
          {resp && (
            <span className="muted">
              {resp.total.toLocaleString()}건 · {resp.page}/{pages}쪽
            </span>
          )}
        </div>
      </form>

      {error && <div className="banner">{error}</div>}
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
                {n.is_open ? <DdayBadge deadline={n.deadline} dDay={n.d_day} /> : null}
                <span className={`badge ${n.is_open ? "SATISFIED" : "UNSATISFIED"}`}>{n.is_open ? "모집 중" : "마감"}</span>
                <SaveStar
                  compact
                  notice={{ notice_id: n.notice_id, title: n.title, deadline: n.deadline, source: n.source_system, organization: n.organization }}
                />
              </span>
            </div>
            <div className="meta">
              {n.organization ?? "기관 미상"}
              {n.category ? ` · ${n.category}` : ""}
              {(n.region_label ?? n.region) ? ` · 지역 ${n.region_label ?? n.region}` : ""} · 마감 {n.deadline ?? "상시·미정"}
              <br />
              출처 {SOURCE[n.source_system] ?? n.source_system} · 수집 {n.fetched_at ? day(n.fetched_at) : "미상"}
              {n.detail_url ? (
                <>
                  {" · "}
                  <a href={safeUrl(n.detail_url)} target="_blank" rel="noreferrer">
                    공고 원문
                  </a>
                </>
              ) : null}
            </div>
            <div className="row card-actions">
              <Link href={`/notices/${encodeURIComponent(n.notice_id)}`}>공고 상세</Link>
              <AskButton noticeId={n.notice_id} title={n.title} className="btn primary" />
            </div>
          </section>
        ))}
      </div>

      {resp && pages > 1 && (
        <div className="row pager">
          <button type="button" onClick={() => go(1)} disabled={loading || filter.page <= 1}>
            처음
          </button>
          <button type="button" onClick={() => go(filter.page - 1)} disabled={loading || filter.page <= 1}>
            이전
          </button>
          <span className="muted">
            {filter.page} / {pages}
          </span>
          <button type="button" onClick={() => go(filter.page + 1)} disabled={loading || filter.page >= pages}>
            다음
          </button>
          <button type="button" onClick={() => go(pages)} disabled={loading || filter.page >= pages}>
            끝
          </button>
        </div>
      )}
    </>
  );
}
