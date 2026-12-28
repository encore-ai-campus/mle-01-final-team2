"use client";
// 관리자 모니터링. API 프로세스의 Prometheus 지표 요약(GET /api/admin/monitoring)을 30초마다 다시 읽는다.
// 값은 API가 켜진 뒤 누적이다(재시작하면 0부터). 긴 기간 추세·알림은 Grafana(Alloy → Grafana Cloud)에서 본다.
// Grafana는 서버 환경변수 GRAFANA_DASHBOARD_URL(링크)·GRAFANA_EMBED_URL(공개 대시보드 iframe)이 있을 때만 보인다.
import { useCallback, useEffect, useState } from "react";

import StatusScreen from "@/components/StatusScreen";
import { apiFetch } from "@/lib/auth";
import { caughtMessage, SOURCE, errorMessage, verdictView } from "@/lib/labels";
import AdminNav from "@/components/AdminNav";

type Route = { method: string; route: string; requests: number; errors_4xx: number; errors_5xx: number; p50_ms: number | null; p95_ms: number | null; avg_ms: number | null };
type Mon = {
  generated_at: number;
  process: { started_at: number; uptime_seconds: number };
  requests: { total: number; errors_5xx: number; errors_4xx: number; error_rate: number | null; p50_ms: number | null; p95_ms: number | null };
  routes: Route[];
  verdicts: Record<string, number>;
  data: {
    loaded: boolean;
    notices: Record<string, number> | null;
    snapshot: string | null;
    stale_hours: number | null;
    sources: { source: string; age_hours: number; stale: boolean }[];
    stale: boolean;
  };
  llm: { loaded: boolean; providers: string[]; breakers: Record<string, string>; open_breakers?: string[]; roles: Record<string, string[]>; error?: string };
  grafana: { dashboard_url: string | null; embed_url: string | null };
};

const REFRESH_MS = 30_000;
const DOC_URL = "https://github.com/encore-ai-campus/mle-01-final-team2/blob/main/docs/guides/GUIDE_%EB%AA%A8%EB%8B%88%ED%84%B0%EB%A7%81_v0.1.md";
// 화면(공고 찾기)과 같은 네 구분, 같은 순서. 서버는 기본 조건 충족을 BASIC_MET으로 따로 센다(2026-12-28)
const VERDICT_ORDER = ["ELIGIBLE", "BASIC_MET", "NEEDS_CHECK", "NOT_ELIGIBLE"];
const verdictOf = (k: string) => (k === "BASIC_MET" ? verdictView("NEEDS_CHECK", true) : verdictView(k));

const n = (x: number | null | undefined) => (x == null ? "—" : x.toLocaleString());
const msText = (x: number | null | undefined) => (x == null ? "—" : x >= 1000 ? `${(x / 1000).toFixed(2)}초` : `${Math.round(x)}ms`);
const pct = (x: number | null | undefined) => (x == null ? "—" : `${(x * 100).toFixed(x < 0.01 ? 2 : 1)}%`);
const hours = (h: number) => (h < 1 ? `${Math.round(h * 60)}분` : h < 48 ? `${h.toFixed(1)}시간` : `${(h / 24).toFixed(1)}일`);

function uptime(sec: number): string {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return d ? `${d}일 ${h}시간` : h ? `${h}시간 ${m}분` : `${m}분`;
}

// 가로 막대(색만이 아니라 숫자도 함께 적는다)
function Bar({ value, max, tone }: { value: number; max: number; tone?: "ok" | "warn" | "bad" }) {
  const w = max > 0 ? Math.max(2, Math.round((value / max) * 100)) : 0;
  const color = tone === "bad" ? "var(--bad)" : tone === "warn" ? "var(--warn)" : "var(--accent)";
  return (
    <span aria-hidden style={{ display: "inline-block", width: 120, height: 8, background: "var(--line)", borderRadius: 4, verticalAlign: "middle", marginRight: 8 }}>
      <span style={{ display: "block", width: `${w}%`, height: "100%", background: color, borderRadius: 4 }} />
    </span>
  );
}

export default function MonitoringPage() {
  const [data, setData] = useState<Mon | null>(null);
  const [code, setCode] = useState(0);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [checkedAt, setCheckedAt] = useState("");
  const [auto, setAuto] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    apiFetch("/api/admin/monitoring")
      .then(async (r) => {
        const d = await r.json().catch(() => null);
        setCode(r.status);
        if (r.ok) {
          setData(d as Mon);
          setErr("");
        } else setErr(errorMessage(d, r.status));
      })
      .catch((e) => setErr(caughtMessage(e)))
      .finally(() => {
        setLoading(false);
        setCheckedAt(new Date().toLocaleTimeString("ko-KR"));
      });
  }, []);

  useEffect(() => load(), [load]);
  useEffect(() => {
    if (!auto) return;
    const t = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, REFRESH_MS);
    return () => clearInterval(t);
  }, [auto, load]);

  if (code === 401 || code === 403) return <main><StatusScreen code="ROLE_DENIED" /></main>;

  const req = data?.requests;
  const rate = req?.error_rate ?? null;
  const rateTone = rate == null ? undefined : rate >= 0.05 ? "bad" : rate >= 0.01 ? "warn" : "ok";
  const p95Tone = req?.p95_ms == null ? undefined : req.p95_ms >= 3000 ? "bad" : req.p95_ms >= 1000 ? "warn" : "ok";
  const maxReq = Math.max(0, ...(data?.routes ?? []).map((r) => r.requests));
  const maxP95 = Math.max(0, ...(data?.routes ?? []).map((r) => r.p95_ms ?? 0));
  const verdictTotal = Object.values(data?.verdicts ?? {}).reduce((a, b) => a + b, 0);
  const openBreakers = data?.llm.open_breakers ?? [];
  const g = data?.grafana;

  return (
    <main>
      <h1>운영 · 모니터링</h1>
      <AdminNav />
      <div className="muted">API 서버가 켜진 뒤 누적된 지표입니다(재시작하면 0부터). 긴 기간 추세·알림은 Grafana에서 봅니다.</div>
      <div className="row">
        <button type="button" onClick={load} disabled={loading}>
          {loading ? "불러오는 중…" : "지금 새로 고침"}
        </button>
        <label style={{ flexDirection: "row", alignItems: "center" }}>
          <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> 30초마다 자동 갱신
        </label>
        <span className="muted">마지막 갱신 {checkedAt || "-"}</span>
      </div>
      {err && <div className="banner">모니터링 지표를 불러오지 못했습니다: {err}</div>}
      {!data && !err && <div className="muted">불러오는 중…</div>}

      {data && req && (
        <>
          <section className="panel">
            <div className="card-head">
              <h2>핵심 지표</h2>
              <span className="muted">가동 {uptime(data.process.uptime_seconds)}</span>
            </div>
            <div className="kpis">
              <div className="kpi">
                <div className="muted">요청 수</div>
                <strong>{n(req.total)}</strong>
                <div className="muted">4xx {n(req.errors_4xx)}</div>
              </div>
              <div className="kpi">
                <div className="muted">오류율(5xx)</div>
                <strong className={rateTone === "bad" ? "st-bad" : rateTone === "ok" ? "st-ok" : undefined}>{pct(rate)}</strong>
                <div className="muted">5xx {n(req.errors_5xx)}건</div>
              </div>
              <div className="kpi">
                <div className="muted">p95 지연(전체)</div>
                <strong className={p95Tone === "bad" ? "st-bad" : undefined}>{msText(req.p95_ms)}</strong>
                <div className="muted">p50 {msText(req.p50_ms)}</div>
              </div>
              <div className="kpi">
                <div className="muted">데이터 신선도</div>
                {!data.data.loaded ? (
                  <>
                    <strong>—</strong>
                    <div className="muted">엔진이 아직 안 올라옴</div>
                  </>
                ) : data.data.stale ? (
                  <>
                    <strong className="st-bad">○ 늦음</strong>
                    <div className="muted">기준 {data.data.stale_hours ?? "-"}시간 초과 출처 있음</div>
                  </>
                ) : (
                  <>
                    <strong className="st-ok">● 정상</strong>
                    <div className="muted">스냅숏 {data.data.snapshot ?? "-"}</div>
                  </>
                )}
              </div>
              <div className="kpi">
                <div className="muted">LLM</div>
                {!data.llm.loaded ? (
                  <>
                    <strong>—</strong>
                    <div className="muted">라우터 없음{data.llm.error ? `(${data.llm.error})` : ""}</div>
                  </>
                ) : openBreakers.length ? (
                  <>
                    <strong className="st-bad">○ 차단 {openBreakers.length}</strong>
                    <div className="muted">{openBreakers.join(", ")}</div>
                  </>
                ) : (
                  <>
                    <strong className="st-ok">● 정상</strong>
                    <div className="muted">provider {data.llm.providers.length}개</div>
                  </>
                )}
              </div>
            </div>
          </section>

          <section className="panel">
            <h2>라우트별 요청·지연</h2>
            <div className="meta">라우트는 템플릿 단위입니다(실제 ID는 지표에 넣지 않음). 지연은 히스토그램 버킷으로 어림한 값입니다.</div>
            {data.routes.length === 0 ? (
              <div className="muted">아직 요청이 없습니다.</div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>라우트</th>
                      <th>요청</th>
                      <th>4xx</th>
                      <th>5xx</th>
                      <th>p50</th>
                      <th>p95</th>
                      <th>평균</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.routes.map((r) => (
                      <tr key={`${r.method} ${r.route}`}>
                        <td>
                          <code>{r.method}</code> {r.route}
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <Bar value={r.requests} max={maxReq} />
                          {n(r.requests)}
                        </td>
                        <td>{n(r.errors_4xx)}</td>
                        <td className={r.errors_5xx ? "st-bad" : undefined}>{n(r.errors_5xx)}</td>
                        <td>{msText(r.p50_ms)}</td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <Bar value={r.p95_ms ?? 0} max={maxP95} tone={(r.p95_ms ?? 0) >= 3000 ? "bad" : (r.p95_ms ?? 0) >= 1000 ? "warn" : "ok"} />
                          {msText(r.p95_ms)}
                        </td>
                        <td>{msText(r.avg_ms)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <div className="status-grid">
            <section className="panel">
              <h2>판정 수</h2>
              <div className="meta">공고 찾기(목록)에서 돌려준 공고별 판정(누적 {n(verdictTotal)}건). 공고 상세의 조건별 검증은 세지 않습니다.</div>
              {verdictTotal === 0 ? (
                <div className="muted">아직 공고 찾기 판정이 없습니다.</div>
              ) : (
                <table>
                  <tbody>
                    {VERDICT_ORDER.map((k) => [k, data.verdicts[k] ?? 0] as const).map(([k, v]) => (
                      <tr key={k}>
                        <th>
                          <span className={`badge ${verdictOf(k).key}`}>{verdictOf(k).text}</span>
                        </th>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <Bar value={v} max={verdictTotal} />
                          {n(v)} ({pct(v / verdictTotal)})
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <section className="panel">
              <h2>데이터 신선도</h2>
              <div className="meta">
                출처별 가장 늦은 수집 시각으로부터 지난 시간 · 기준 {data.data.stale_hours ? `${data.data.stale_hours}시간` : "없음"}
              </div>
              {!data.data.loaded ? (
                <div className="muted">공고 엔진이 아직 올라오지 않았습니다(첫 판정·목록 요청 뒤 보입니다).</div>
              ) : (
                <table>
                  <tbody>
                    {data.data.notices && (
                      <tr>
                        <th>공고 수</th>
                        <td>
                          전체 {n(data.data.notices.all)} · 열림 {n(data.data.notices.open)}
                        </td>
                      </tr>
                    )}
                    {data.data.sources.map((x) => (
                      <tr key={x.source}>
                        <th>{SOURCE[x.source] ?? x.source}</th>
                        <td>
                          <span className={x.stale ? "st-bad" : "st-ok"}>{x.stale ? "○ 늦음 " : "● "}</span>
                          {hours(x.age_hours)} 전
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <section className="panel">
              <h2>LLM 차단기</h2>
              <div className="meta">이름과 상태만 보입니다(주소·키 없음). 실제 연결 확인은 시스템 상태 화면에서 합니다.</div>
              {!data.llm.loaded || data.llm.providers.length === 0 ? (
                <div className="muted">설정된 provider가 없습니다.</div>
              ) : (
                <table>
                  <tbody>
                    {data.llm.providers.map((p) => {
                      const open = data.llm.breakers[p] === "open";
                      return (
                        <tr key={p}>
                          <th>{p}</th>
                          <td>
                            <span className={open ? "st-bad" : "st-ok"}>{open ? "○ 차단(open)" : "● 정상(closed)"}</span>
                          </td>
                        </tr>
                      );
                    })}
                    {Object.keys(data.llm.roles).length > 0 && (
                      <tr>
                        <th>역할 배정</th>
                        <td className="muted">
                          {Object.entries(data.llm.roles)
                            .map(([k, v]) => `${k}=${v.join("/")}`)
                            .join(", ")}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              )}
            </section>
          </div>

          <section className="panel">
            <div className="card-head">
              <h2>Grafana</h2>
              {g?.dashboard_url && (
                <a href={g.dashboard_url} target="_blank" rel="noopener noreferrer">
                  Grafana에서 열기 ↗
                </a>
              )}
            </div>
            {g?.embed_url ? (
              <iframe
                src={g.embed_url}
                title="Grafana 대시보드"
                sandbox="allow-scripts allow-same-origin"
                referrerPolicy="no-referrer"
                loading="lazy"
                style={{ width: "100%", height: 640, border: "1px solid var(--line)", borderRadius: 8, marginTop: 10, background: "var(--bg)" }}
              />
            ) : g?.dashboard_url ? (
              <div className="muted">임베드 주소(GRAFANA_EMBED_URL)가 없어 링크만 보입니다. 공개 대시보드를 만들면 이 자리에 바로 보입니다.</div>
            ) : (
              <div className="muted">
                Grafana가 아직 연결되지 않았습니다. API 서버 .env에 <code>GRAFANA_DASHBOARD_URL</code>(대시보드 링크)과{" "}
                <code>GRAFANA_EMBED_URL</code>(공개 대시보드 주소, 선택)을 넣고 API를 다시 띄우세요.{" "}
                <a href={DOC_URL} target="_blank" rel="noopener noreferrer">
                  설정 방법(모니터링 가이드)
                </a>
              </div>
            )}
          </section>
        </>
      )}
    </main>
  );
}
