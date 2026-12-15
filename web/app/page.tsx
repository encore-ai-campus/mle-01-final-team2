"use client";
// 홈(/): 서비스 소개와 공고 숫자 요약(2026-12-08 사용자 요청). 숫자를 누르면 공고 찾기의 '전체 공고 둘러보기'로 가서
// 그 필터(출처·마감 임박)로 마감 가까운 순 정렬해 보인다. 숫자는 GET /api/notices의 total(size=1)로 센다.
// 이 API는 로그인이 필요해 로그인 전에는 숫자 대신 안내를 보인다. 수집 시각은 공개 API(/api/meta)에서 읽는다.
import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";

import { apiFetch, useAuth } from "@/lib/auth";

const SOON_DAYS = 7;
// 관계 그래프는 canvas·window를 써서 서버에서 그리지 않는다. 라이브러리(react-force-graph-2d)도 이때 따로 받는다
const HomeGraph = dynamic(() => import("@/components/HomeGraph"), {
  ssr: false,
  loading: () => <div className="hg-stage hg-empty" style={{ height: 460 }}>그래프를 불러오는 중…</div>,
});

type StatKey = "all" | "open" | "soon" | "bizinfo" | "kstartup";
type Stat = { key: StatKey; label: string; sub: string; query: Record<string, string>; href: string; tone?: "main" | "urgent" | "src" };

const STATS: Stat[] = [
  { key: "open", label: "모집 중 공고", sub: "지금 신청을 받는 공고", query: {}, href: "/find?view=all&sort=deadline", tone: "main" },
  { key: "soon", label: "마감 임박", sub: `${SOON_DAYS}일 안에 마감`, query: { deadline_within_days: String(SOON_DAYS) }, href: "/find?view=all&soon=1&sort=deadline", tone: "urgent" },
  { key: "bizinfo", label: "기업마당", sub: "모집 중", query: { source: "BIZINFO" }, href: "/find?view=all&source=BIZINFO&sort=deadline", tone: "src" },
  { key: "kstartup", label: "K-Startup", sub: "모집 중", query: { source: "KSTARTUP" }, href: "/find?view=all&source=KSTARTUP&sort=deadline", tone: "src" },
  { key: "all", label: "전체 수집 공고", sub: "마감 공고 포함", query: { include_closed: "true" }, href: "/find?view=all&closed=1&sort=deadline" },
];

type Counts = Partial<Record<StatKey, number>>;
type Meta = { data_as_of?: Record<string, string> };

export default function HomePage() {
  const { ready, session, enabled } = useAuth();
  const [counts, setCounts] = useState<Counts>({});
  const [state, setState] = useState<"idle" | "loading" | "login" | "error" | "done">("idle");
  const [asOf, setAsOf] = useState("");

  useEffect(() => {
    fetch("/api/meta", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((m: Meta | null) => {
        const t = Object.values(m?.data_as_of ?? {}).sort().pop();
        if (t) setAsOf(t.slice(0, 10));
      })
      .catch(() => {
        /* 수집 시각을 못 읽으면 표시하지 않는다 */
      });
  }, []);

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    setState("loading");
    Promise.all(
      STATS.map(async (st) => {
        const qs = new URLSearchParams({ page: "1", size: "1", ...st.query });
        const r = await apiFetch(`/api/notices?${qs}`, { cache: "no-store" });
        if (r.status === 401) throw new Error("login");
        if (!r.ok) throw new Error("fail");
        const d = (await r.json()) as { total?: number };
        return [st.key, typeof d.total === "number" ? d.total : undefined] as const;
      }),
    )
      .then((rows) => {
        if (!alive) return;
        setCounts(Object.fromEntries(rows) as Counts);
        setState("done");
      })
      .catch((e: Error) => {
        if (alive) setState(e.message === "login" ? "login" : "error");
      });
    return () => {
      alive = false;
    };
  }, [ready, session]);

  const num = (k: StatKey) => {
    if (state === "done" && counts[k] != null) return counts[k]!.toLocaleString();
    if (state === "loading" || state === "idle") return "…";
    return "—";
  };

  return (
    <main className="home">
      <section className="home-hero">
        <div>
          <h1>
            우리 회사가 신청할 수 있는 지원사업,
            <br className="br-wide" /> 공고문 근거와 함께 확인하세요
          </h1>
          <p className="lead">
            기업마당·K-Startup 공고의 자격 요건을 회사 조건과 하나씩 맞춰 보고, 공고마다 <strong>조건 충족 · 확인 필요 · 조건 미충족</strong>으로 나눕니다. 판단에
            쓴 공고문 문장을 함께 보여 드립니다.
          </p>
          <div className="row home-cta">
            <Link href="/find" className="btn primary btn-lg">
              내 조건으로 공고 찾기
            </Link>
            <Link href="/find?view=all&soon=1&sort=deadline" className="btn btn-lg">
              마감 임박 공고 보기
            </Link>
          </div>
        </div>
        {/* 판정 화면을 줄인 예시(실제 공고·판정이 아님) */}
        <figure className="sheet" aria-label="판정 예시">
          <div className="sheet-head">
            <strong>예비창업 지원사업 (예시)</strong>
            <span className="sheet-tag">예시 화면</span>
          </div>
          <table>
            <thead>
              <tr>
                <th>요건</th>
                <th>공고 조건</th>
                <th>내 조건</th>
                <th>결과</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>사업장 소재지</td>
                <td>전국</td>
                <td>서울</td>
                <td>
                  <span className="badge SATISFIED">✓ 충족</span>
                </td>
              </tr>
              <tr>
                <td>창업 여부</td>
                <td>예비창업자</td>
                <td>예비창업자</td>
                <td>
                  <span className="badge SATISFIED">✓ 충족</span>
                </td>
              </tr>
              <tr>
                <td>대표자 나이</td>
                <td>만 39세 이하</td>
                <td>입력 안 함</td>
                <td>
                  <span className="badge UNKNOWN">? 모름</span>
                </td>
              </tr>
            </tbody>
          </table>
          <blockquote className="sheet-quote">
            <cite>공고문 · 신청 자격</cite>
            &ldquo;공고일 기준 사업자 등록이 없는 만 39세 이하 예비창업자&rdquo;
          </blockquote>
          <div className="sheet-foot">
            <span>판정</span>
            <span className="badge stamp NEEDS_CHECK">? 확인 필요</span>
          </div>
        </figure>
      </section>

      <section className="home-stats" aria-labelledby="home-stats-title">
        <div className="home-stats-head">
          <h2 id="home-stats-title">지금 모집 중인 지원사업</h2>
          <span className="muted">{asOf ? `수집 기준 ${asOf}` : ""}</span>
        </div>
        {state === "login" && (
          <div className="banner info">
            공고 수는 로그인하면 보입니다. <Link href="/login">로그인</Link>
            {!enabled ? " (로그인 설정이 없는 개발 환경입니다)" : ""}
          </div>
        )}
        {state === "error" && <div className="banner">공고 수를 불러오지 못했습니다. 잠시 뒤 다시 열어 주세요.</div>}
        <div className="stat-cards">
          {STATS.map((st) => (
            <Link key={st.key} href={st.href} className={`stat-card${st.tone ? ` ${st.tone}` : ""}`} aria-label={`${st.label}${state === "done" ? ` ${num(st.key)}건` : ""}, 마감 가까운 순으로 보기`}>
              <span className="stat-card-label">{st.label}</span>
              {state === "login" || state === "error" ? (
                <span className="stat-card-num is-empty">{state === "login" ? "로그인 후 표시" : "불러오지 못함"}</span>
              ) : (
                <span className="stat-card-num">
                  {num(st.key)}
                  <small>건</small>
                </span>
              )}
              <span className="stat-card-sub">
                {st.sub}
                <span className="stat-card-go" aria-hidden="true">
                  보기
                </span>
              </span>
            </Link>
          ))}
        </div>
        <div className="muted home-stats-note">숫자를 누르면 공고 찾기에서 마감이 가까운 순으로 보여 드립니다.</div>
      </section>

      <section className="home-graph" aria-labelledby="home-graph-title">
        <div className="home-stats-head">
          <h2 id="home-graph-title">공고 뒤의 관계 그래프</h2>
          <span className="muted">공고 · 기관 · 신청 대상 · 지역 · 법령</span>
        </div>
        <p className="muted home-graph-lead">
          지원각은 공고 요건을 그래프로 정리해 판정합니다. &lsquo;중소기업&rsquo; 같은 신청 대상은 법령 정의로, 공고는 주관 기관과 지역으로 이어집니다.
        </p>
        <HomeGraph />
      </section>

      <section className="home-steps" aria-label="이용 방법">
        <h2>이렇게 확인합니다</h2>
        <ol>
          <li>
            <span className="step-no">1</span>
            <strong>조건 입력</strong>
            <span>지역·업력·대표자 나이·규모처럼 아는 것만 넣으세요. 비워 둔 칸은 &lsquo;모름&rsquo;으로 봅니다.</span>
          </li>
          <li>
            <span className="step-no">2</span>
            <strong>세 가지로 판정하고 근거 붙이기</strong>
            <span>공고 조건과 하나씩 맞춰 충족·확인 필요·미충족으로 나누고, 판정마다 공고 원문 문장을 붙입니다.</span>
          </li>
          <li>
            <span className="step-no">3</span>
            <strong>공고에 질문</strong>
            <span>오른쪽 아래 각이에게 지원 내용·서류·일정을 물으면 원문을 인용해 답합니다.</span>
          </li>
        </ol>
      </section>
    </main>
  );
}
