"use client";
// SCR-06 운영 현황. 위: M-01 운영 지표·수집 상태·큐(OpsStatus). 아래: /health·/health/llm·/health/graph·/health/index 카드.
// 상태는 글자로도 적는다(색에만 의존하지 않음). 요건 검수 큐는 /admin/reviews, 오류 제보는 /admin/reports, 지표·Grafana는 /admin/monitoring.
import { useCallback, useEffect, useState } from "react";

import OpsStatus from "@/components/OpsStatus";
import { caughtMessage, errorMessage, s } from "@/lib/labels";
import { apiFetch } from "@/lib/auth";
import AdminNav from "@/components/AdminNav";

type Kind = "app" | "llm" | "graph" | "index";
type Result = { loading: boolean; httpOk: boolean; status: number; data: Record<string, unknown> | null; error: string };
type Fact = { label: string; value: string; ok?: boolean };
// ok: 정상, warn: 쓸 수는 있지만 모자람(예: 설명 모델 없이 규칙 템플릿만), bad: 이상
type Level = "ok" | "warn" | "bad";
type Judged = { level: Level; note?: string; facts: Fact[] };
const LEVEL_TEXT: Record<Level, string> = { ok: "정상", warn: "주의", bad: "이상" };
const LEVEL_CLASS: Record<Level, string> = { ok: "SATISFIED", warn: "UNKNOWN", bad: "UNSATISFIED" };
// 설명을 실제로 만드는 모델 provider로 보지 않는 이름(모델 없이 판정·요건 목록만 내는 대체 경로)
const TEMPLATE_PROVIDERS = new Set(["rule_template", "template"]);

const KINDS: { kind: Kind; title: string; desc: string }[] = [
  { kind: "app", title: "API 서버", desc: "GET /health · 외부 접속 없이 설정 여부만" },
  { kind: "llm", title: "설명 모델(LLM)", desc: "GET /health/llm · provider 연결과 차단기 상태" },
  { kind: "graph", title: "그래프 DB(Neo4j)", desc: "GET /health/graph · 연결 확인" },
  { kind: "index", title: "검색 색인", desc: "GET /health/index · 밀집 벡터·청크 수" },
];

const yes = (v: unknown) => v === true || v === "ok" || v === "up" || v === "healthy" || v === "closed";

const lv = (ok: boolean): Level => (ok ? "ok" : "bad");

function judge(kind: Kind, r: Result): Judged {
  const d = r.data ?? {};
  if (!r.httpOk) return { level: "bad", facts: [{ label: "응답", value: r.error || `HTTP ${r.status}`, ok: false }] };
  if (kind === "app") {
    const conf = (d.configured as Record<string, boolean>) ?? {};
    const missing = Object.entries(conf).filter(([, v]) => !v).map(([k]) => k);
    return {
      level: d.status !== "ok" ? "bad" : missing.length ? "warn" : "ok",
      note: missing.length ? `설정 안 됨: ${missing.join(", ")}` : undefined,
      facts: [
        { label: "상태", value: s(d.status), ok: d.status === "ok" },
        { label: "환경", value: s(d.environment) },
        ...Object.entries(conf).map(([k, v]) => ({ label: `${k} 설정`, value: v ? "있음" : "설정 안 됨", ok: !!v })),
      ],
    };
  }
  if (kind === "graph") {
    return {
      level: lv(!!d.reachable),
      facts: [
        { label: "설정", value: d.configured ? "있음" : "설정 안 됨", ok: !!d.configured },
        { label: "연결", value: d.reachable ? "닿음" : "닿지 않음", ok: !!d.reachable },
      ],
    };
  }
  if (kind === "index") {
    const chunks = Number(d.chunks ?? 0);
    return {
      level: chunks <= 0 ? "bad" : d.dense ? "ok" : "warn",
      note: chunks > 0 && !d.dense ? "밀집 벡터 없이 키워드 검색만" : undefined,
      facts: [
        { label: "밀집 벡터", value: d.dense ? "켜짐(하이브리드)" : "꺼짐(BM25만)", ok: !!d.dense },
        { label: "청크 수", value: chunks.toLocaleString(), ok: chunks > 0 },
        { label: "임베딩 모델", value: s(d.model) || "없음" },
      ],
    };
  }
  // llm: providers 모양이 provider별 객체 또는 목록일 수 있어 너그럽게 읽는다
  const providers = d.providers;
  const facts: Fact[] = [];
  const models: string[] = [];
  let template = false;
  const list: [string, unknown][] = Array.isArray(providers)
    ? providers.map((p, i) => [s((p as Record<string, unknown>)?.name ?? i), p])
    : Object.entries((providers as Record<string, unknown>) ?? {});
  for (const [name, p] of list) {
    const o = typeof p === "object" && p !== null ? (p as Record<string, unknown>) : { ok: p };
    const ok = yes(o.ok ?? o.reachable ?? o.status ?? o.healthy);
    const isTemplate = TEMPLATE_PROVIDERS.has(name);
    if (ok && isTemplate) template = true;
    if (ok && !isTemplate) models.push(name);
    facts.push({
      label: isTemplate ? `${name} (규칙 템플릿)` : name,
      value: ok ? "연결됨" : `연결 안 됨${o.error ? ` (${s(o.error)})` : ""}`,
      ok,
    });
  }
  const roles = d.roles as Record<string, unknown> | undefined;
  if (roles) facts.push({ label: "역할 배정", value: Object.entries(roles).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(" → ") : s(v)}`).join("\n") });
  if (!list.length) facts.push({ label: "provider", value: "설정 안 됨", ok: false });
  // 규칙 템플릿만 붙어 있으면 판정·요건 목록은 나가지만 설명 문장은 없다 → '정상'이 아니라 '주의'
  if (models.length) return { level: "ok", facts };
  if (template) return { level: "warn", note: "설명 모델 없음 · 규칙 템플릿만", facts };
  return { level: "bad", note: "연결된 provider 없음", facts };
}

export default function AdminPage() {
  const [res, setRes] = useState<Record<Kind, Result>>(() => {
    const init = { loading: true, httpOk: false, status: 0, data: null, error: "" };
    return { app: init, llm: init, graph: init, index: init };
  });
  const [checkedAt, setCheckedAt] = useState("");
  const [allowed, setAllowed] = useState(false);

  const refresh = useCallback(() => {
    setCheckedAt(new Date().toLocaleString("ko-KR"));
    for (const { kind } of KINDS) {
      setRes((r) => ({ ...r, [kind]: { ...r[kind], loading: true } }));
      apiFetch(`/api/health/${kind}`)
        .then(async (r) => {
          const d = await r.json().catch(() => null);
          setRes((x) => ({ ...x, [kind]: { loading: false, httpOk: r.ok, status: r.status, data: d, error: r.ok ? "" : errorMessage(d, r.status) } }));
        })
        .catch((e) => setRes((x) => ({ ...x, [kind]: { loading: false, httpOk: false, status: 0, data: null, error: caughtMessage(e) } })));
    }
  }, []);

  useEffect(() => {
    if (allowed) refresh(); // 권한이 없으면 부르지도 보이지도 않는다
  }, [allowed, refresh]);

  return (
    <main>
      <h1>운영 현황</h1>
      <AdminNav />
      <OpsStatus onAccess={setAllowed} />
      {allowed && (
        <>
          <h2 className="sub">시스템 상태</h2>
          <div className="muted">
            주소·키는 보이지 않고 이름과 상태만 보입니다. 확인 시각 {checkedAt || "-"}{" "}
            <button type="button" className="link" onClick={refresh}>
              다시 확인
            </button>
          </div>
          <div className="status-grid">
            {KINDS.map(({ kind, title, desc }) => {
              const r = res[kind];
              const j = r.loading ? null : judge(kind, r);
              return (
                <section className="panel" key={kind}>
                  <div className="card-head">
                    <h2>{title}</h2>
                    {r.loading ? (
                      <span className="badge">확인 중</span>
                    ) : (
                      <span className={`badge ${LEVEL_CLASS[j!.level]}`}>
                        {LEVEL_TEXT[j!.level]}
                        {j!.note ? `(${j!.note})` : ""}
                      </span>
                    )}
                  </div>
                  <div className="meta">{desc}</div>
                  {j && (
                    <table>
                      <tbody>
                        {j.facts.map((f, i) => (
                          <tr key={i}>
                            <th>{f.label}</th>
                            <td>
                              {f.ok === undefined ? null : <span className={f.ok ? "st-ok" : "st-bad"}>{f.ok ? "● " : "○ "}</span>}
                              {f.value}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {r.data && (
                    <details>
                      <summary className="muted">응답 원문(JSON)</summary>
                      <pre>{JSON.stringify(r.data, null, 2)}</pre>
                    </details>
                  )}
                </section>
              );
            })}
          </div>
        </>
      )}
    </main>
  );
}
