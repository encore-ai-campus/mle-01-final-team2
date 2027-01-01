"use client";
// 어시스턴트 한 턴: 안내 배너 → 되묻기 → 판정 카드 → 정의 → 설명(인용) → 검색 근거(접힘) → 처리 과정(접힘).
// 검색 근거는 기본으로 접어 두고, 펼치거나 답변의 인용 번호를 누르면 열린다(2026-12-08).
// 내부 코드(의도·사유 코드·구역 키·검색 점수·모델 이름)는 사용자 화면에 그대로 내지 않고 '처리 과정 보기'(기본 접힘)에만 둔다.
import { Fragment, useEffect, useState } from "react";
import { ProvisionalTag } from "./ProvisionalTag";

import type { AgentEvent } from "@/lib/sse";
import { answerTokens, buildTurn, lawArticleLabel, UNPARSED, type Chunk, type NoticeView, type TurnView } from "@/lib/chat";
import { OUTCOME, reasonText, sectionLabel } from "@/lib/chatLabels";
import { DdayBadge, MaybeRegionNote, PastYearNote } from "@/components/NoticeBits";
import { AGENT, attrLabel, condReason, day, reasonLabel, ROUTE_METHOD, s, safeUrl, SOURCE, STATUS, unescapeMd, verdictView } from "@/lib/labels";
import { OWN_MODEL_ON_NOTE } from "@/lib/ownModel";
import EvidenceCell from "@/components/EvidenceCell";

type Props = {
  events: AgentEvent[];
  turnKey: string;
  running?: boolean;
  onAskContinue?: () => void;
  showNoticeLink?: boolean;
  /** 판정 카드의 '이 공고에 질문'. 다음 질문의 대상 공고(notice_id)를 이 공고로 정한다. */
  onAskNotice?: (id: string, title: string) => void;
};

export default function ChatResult({ events, turnKey, running, onAskContinue, showNoticeLink = true, onAskNotice }: Props) {
  const v = buildTurn(events);
  const [hit, setHit] = useState<string | null>(null);
  const [sourcesOpen, setSourcesOpen] = useState(false);

  function jump(chunkId: string) {
    setHit(chunkId);
    setSourcesOpen(true); // 접힌 검색 근거를 연 뒤(다음 그리기 후) 그 구역으로 옮긴다
    requestAnimationFrame(() =>
      document.getElementById(chunkDom(turnKey, chunkId))?.scrollIntoView({ behavior: "smooth", block: "center" }),
    );
  }

  return (
    <div className="turn">
      {running && <Progress v={v} />}
      {v.banners.map((b, i) => (
        <div className="banner" key={i} title={b.code ? s(b.code) : undefined}>
          {s(b.text ?? b.message) || reasonText(b.code) || "안내가 있습니다."}
        </div>
      ))}
      {v.ask && (
        <div className="panel ask">
          <div>
            <strong>되묻기 {s(v.ask.ask_count)}/2</strong> · {s(v.ask.text)}
          </div>
          {onAskContinue && (
            <div className="row">
              <span className="muted">위 &lsquo;내 조건&rsquo;을 채워 다시 보내거나,</span>
              <button type="button" onClick={onAskContinue} disabled={running}>
                입력 없이 계속
              </button>
            </div>
          )}
        </div>
      )}
      {v.definitions.map((d, i) => (
        <DefinitionCard key={i} d={d} />
      ))}
      {(v.segments.length > 0 || v.done) && (
        <div className="panel">
          <h2>설명</h2>
          {v.segments.map((seg, i) => (
            <div className={`answer${seg.template ? " template" : ""}`} key={i}>
              {seg.agent && (v.segments.length > 1 || v.steps.length > 1) ? <span className="agent-tag">{AGENT[seg.agent] ?? seg.agent}</span> : null}
              {seg.agent === "graph_query" && v.graphRows && !seg.template ? (
                <GraphRows e={v.graphRows} />
              ) : (
                <Cited text={seg.text} chunks={v.chunks} onJump={jump} />
              )}
            </div>
          ))}
          {v.done && (
            <div className="meta">
              {s(v.done.disclaimer)}
              {v.done.outcome && s(v.done.outcome) !== "answered" ? (
                <>
                  {v.done.disclaimer ? <br /> : null}
                  {OUTCOME[s(v.done.outcome)] ?? "처리 결과 확인 필요"}
                  {reasonText(v.done.reason_code) ? ` · ${reasonText(v.done.reason_code)}` : ""}
                </>
              ) : null}
              {v.done.own_model_only === true && ["degraded", "failed"].includes(s(v.done.outcome)) && (
                <>
                  <br />
                  {OWN_MODEL_ON_NOTE}
                </>
              )}
              {v.done.handoff === true && (
                <>
                  <br />
                  확인하지 못한 내용을 담당자 확인 목록에 남겼습니다. 질문 내용은 남기지 않았습니다.
                </>
              )}
            </div>
          )}
        </div>
      )}
      {/* 답(설명)을 먼저 보이고 판정 카드는 그 아래에 둔다(2026-12-08 화면 정비: 카드가 길어 답이 안 보이던 문제) */}
      {v.notices.length > 0 && (v.segments.length > 0 || v.done) && <div className="turn-label">{v.notices.some((n) => n.verdict?.browse) ? "관련 공고" : "판정한 공고"} {v.notices.length}건</div>}
      {v.notices.map((n) => (
        <VerdictCard key={n.id} n={n} showLink={showNoticeLink} turnKey={turnKey} hit={hit} onAsk={onAskNotice} />
      ))}
      {v.chunks.some((c) => c.agent !== UNPARSED) && <Retrieval v={v} turnKey={turnKey} hit={hit} open={sourcesOpen} onToggle={setSourcesOpen} />}
      <Timeline v={v} running={running} />
    </div>
  );
}

/** 진행 중일 때만 보이는 한 줄(지금 어느 단계인지). 자세한 과정은 '처리 과정 보기'에. */
/** 지역 이름. 이름 대신 개념 ID(REGION:1100000000)가 오면 내부 코드라 보이지 않는다(2026-12-05 운영 시험) */
const placeName = (v: unknown) => {
  const t = typeof v === "string" ? v.trim() : "";
  return /^(KR:)?REGION:\d+$/.test(t) ? "" : t;
};

const STEP_TEXT: Record<string, string> = {
  eligibility: "내 조건으로 자격을 따져 보는 중이에요",
  notice_qa: "공고 원문에서 근거를 찾는 중이에요",
  definition: "용어 뜻을 찾아보는 중이에요",
  profile: "입력한 조건을 정리하는 중이에요",
};

const SLOW_MS = 25_000; // 정상 답변의 p95(13~25초)를 넘기면 늦어지고 있다고 알린다

function Progress({ v }: { v: TurnView }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(t);
  }, []);
  const cur = [...v.steps].reverse().find((st) => st.started && !st.ended);
  // 점 세 개가 통통 튀며 지금 단계를 말한다(2026-12-15 챗봇 화면 다듬기)
  const step = cur ? STEP_TEXT[cur.name] ?? `${AGENT[cur.name] ?? "처리"} 중이에요` : "질문을 읽고 있어요";
  return (
    <div className="progress-line" role="status">
      <span className="typing" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
      <span className="muted">
        {step}
        {slow && " · 평소보다 오래 걸리고 있어요. 기다리거나 중지한 뒤 다시 물어보세요."}
      </span>
    </div>
  );
}

const chunkDom = (turnKey: string, chunkId: string) => `chunk-${turnKey}-${chunkId.replace(/[^A-Za-z0-9_-]/g, "_")}`;

function Timeline({ v, running }: { v: TurnView; running?: boolean }) {
  if (!v.route && v.steps.length === 0 && !v.done) return null;
  const plan = (v.route?.plan as string[] | undefined) ?? (v.done?.plan as string[] | undefined) ?? [];
  return (
    <details className="timeline debug" aria-label="처리 과정">
      <summary className="muted">처리 과정 보기{v.steps.length ? ` (${v.steps.length}단계)` : ""}</summary>
      <div className="tl-head">
        <strong>오케스트레이션</strong>
        {plan.length > 0 && <span> · 계획: {plan.map((p) => AGENT[p] ?? p).join(" → ")}</span>}
        {v.route?.method ? <span className="muted"> ({ROUTE_METHOD[s(v.route.method)] ?? s(v.route.method)})</span> : null}
      </div>
      {v.route && (v.route.intent || v.route.reason) ? (
        <div className="muted">
          {v.route.intent ? `의도: ${s(v.route.intent)}` : ""}
          {v.route.intent && v.route.reason ? " · " : ""}
          {v.route.reason ? `이유: ${s(v.route.reason)}` : ""}
        </div>
      ) : null}
      <ol>
        {v.steps.map((st) => {
          const r = v.retrievals.filter((x) => s(x.agent) === st.name);
          return (
            <li key={`${st.step}-${st.name}`}>
              <span className={`tl-status ${st.ended ? "end" : "run"}`}>{st.ended ? "완료" : running ? "진행 중" : "중단"}</span> {AGENT[st.name] ?? st.name}
              {st.outcome ? <span className="muted"> · {st.outcome}</span> : null}
              {r.map((x, i) => (
                <div className="muted" key={i}>
                  검색: &ldquo;{s(x.query)}&rdquo;{x.rewritten ? " (질문 다시 씀)" : ""} · {x.mode === "bm25" ? "키워드(BM25)" : "하이브리드"} ·{" "}
                  {((x.chunks as unknown[]) ?? []).length}건
                </div>
              ))}
            </li>
          );
        })}
      </ol>
      {v.done && (
        <div className="muted">
          결과 코드: {s(v.done.outcome) || "-"}
          {v.done.reason_code ? ` (${s(v.done.reason_code)})` : ""} · 설명 모델: {s(v.done.provider) || "없음"}
          {v.usage ? ` · 토큰 ${s(v.usage.completion_tokens)}` : ""}
        </div>
      )}
      {v.banners.some((b) => b.code) && <div className="muted">안내 코드: {v.banners.map((b) => s(b.code)).filter(Boolean).join(", ")}</div>}
    </details>
  );
}

type GraphRow = { text: string; notice_id?: string; title?: string; deadline?: string };

/** 그래프 질의 결과: 찾은 수·따라간 관계 한 줄, 공고는 제목을 상세 링크로 걸고 마감일·D-day를 붙인다(2026-12-14). */
export function GraphRows({ e }: { e: AgentEvent }) {
  const rows = (e.rows as GraphRow[] | undefined) ?? [];
  const rels = (e.relations as string[] | undefined) ?? [];
  const total = Number(e.total) || rows.length;
  return (
    <div className="graph-rows">
      <p>
        그래프에서 <strong>{total.toLocaleString()}건</strong>을 찾았습니다.
        {rels.length > 0 && <span className="muted"> 따라간 관계: {rels.join(" → ")}</span>}
      </p>
      <ul>
        {rows.map((r, i) => (
          <li key={i}>
            {r.notice_id && r.title ? (
              <>
                <a className="link" href={`/notices/${encodeURIComponent(r.notice_id)}`}>
                  {r.title}
                </a>
                {r.deadline ? <span className="muted"> · 마감 {r.deadline.slice(0, 10)} </span> : null}
                <DdayBadge deadline={r.deadline} />
                {graphRest(r) ? <span className="muted"> · {graphRest(r)}</span> : null}
              </>
            ) : (
              r.text
            )}
          </li>
        ))}
      </ul>
      {total > rows.length && <p className="muted">외 {(total - rows.length).toLocaleString()}건은 질문을 좁히면 더 정확히 볼 수 있습니다.</p>}
    </div>
  );
}

/** 목록 글에서 제목·마감일 조각을 뺀 나머지(출처 등). */
export function graphRest(r: GraphRow): string {
  return r.text
    .split(" · ")
    .filter((p) => p !== r.title && !p.startsWith("마감 "))
    .join(" · ");
}

function Cited({ text, chunks, onJump }: { text: string; chunks: Chunk[]; onJump: (id: string) => void }) {
  const byId = new Map(chunks.map((c) => [c.chunk_id, c]));
  return (
    <>
      {answerTokens(text, new Set(byId.keys())).map((t, i) => {
        if (t.kind === "text") return <Fragment key={i}>{t.text}</Fragment>;
        if (t.kind === "strong") return <strong key={i}>{t.text}</strong>;
        if (t.kind === "def")
          return (
            <span className="cite static def" key={i} title={`위 ‘용어 정의’의 법령 원문${t.term ? ` (${t.term})` : ""}`}>
              정의
            </span>
          );
        const c = byId.get(t.id)!;
        return (
          <button type="button" className="cite" key={i} onClick={() => onJump(c.chunk_id)} title={`${s(c.title)} · ${sectionLabel(c.section)}`}>
            {c.n}
          </button>
        );
      })}
    </>
  );
}

/** 검색 근거를 공고별로 묶는다(같은 공고 제목·링크가 근거마다 되풀이되지 않게). 묶음 순서는 처음 나온 순서, 근거 번호는 그대로 */
export function groupByNotice<T extends { notice_id?: unknown; chunk_id: string }>(chunks: T[]): { key: string; items: T[] }[] {
  const groups = new Map<string, T[]>();
  for (const c of chunks) {
    const key = s(c.notice_id) || `chunk:${c.chunk_id}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(c);
  }
  return [...groups.entries()].map(([key, items]) => ({ key, items }));
}

type RetrievalProps = { v: TurnView; turnKey: string; hit: string | null; open: boolean; onToggle: (open: boolean) => void };

function Retrieval({ v, turnKey, hit, open, onToggle }: RetrievalProps) {
  const found = v.chunks.filter((c) => c.agent !== UNPARSED);
  const groups = groupByNotice(found);
  return (
    <details className="panel" open={open} onToggle={(e) => onToggle((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>
        <strong>검색 근거 보기</strong>{" "}
        <span className="muted">({groups.length > 1 ? `공고 ${groups.length}건 · ` : ""}구역 {found.length}곳)</span>
      </summary>
      <div className="muted">답변의 번호를 누르면 해당 원문 구역으로 이동합니다. &lsquo;인용됨&rsquo;은 답변이 실제로 쓴 구역입니다.</div>
      {groups.map(({ key, items }) => {
        const c0 = items[0];
        return (
          <section className="chunk-group" key={key}>
            <div className="card-head">
              <strong>{s(c0.title) || s(c0.notice_id)}</strong>
              <span className="muted">근거 {items.length}곳</span>
            </div>
            <div className="meta">
              출처 {SOURCE[s(c0.source)] ?? (s(c0.source) || "미상")}
              {c0.notice_id ? (
                <>
                  {" · "}
                  <a href={`/notices/${encodeURIComponent(s(c0.notice_id))}`}>공고 상세</a>
                </>
              ) : null}
              {c0.detail_url ? (
                <>
                  {" · "}
                  <a href={safeUrl(c0.detail_url)} target="_blank" rel="noreferrer">
                    공고 원문
                  </a>
                </>
              ) : null}
            </div>
            <ol className="chunks">
              {items.map((c) => (
                <li key={c.chunk_id} id={chunkDom(turnKey, c.chunk_id)} className={`chunk${hit === c.chunk_id ? " hit" : ""}`}>
                  <div className="card-head">
                    <span title={c.score != null ? `검색 점수 ${Number(c.score).toFixed(3)}` : undefined}>
                      <span className="cite static">{c.n}</span> {sectionLabel(c.section) || "공고 원문"}
                    </span>
                    {v.cited.has(c.chunk_id) && <span className="badge SATISFIED">인용됨</span>}
                  </div>
                  {c.text && <div className="chunk-text">{c.text}</div>}
                </li>
              ))}
            </ol>
          </section>
        );
      })}
    </details>
  );
}

type CardProps = { n: NoticeView; showLink?: boolean; turnKey?: string; hit?: string | null; onAsk?: (id: string, title: string) => void };

export function VerdictCard({ n, showLink = true, turnKey = "card", hit = null, onAsk }: CardProps) {
  const browse = !!n.verdict?.browse;
  const shown = verdictView(s(n.verdict?.verdict), n.verdict?.basic_met);
  return (
    <section className="panel">
      <div className="card-head">
        <h2>{s(n.verdict?.title) || n.id}</h2>
        {/* 조건 없이 물은 소개 모드(browse)에서는 판정 배지를 달지 않는다(2026-12-15) */}
        {n.verdict && !browse && <span className={`badge ${shown.key}`}>{shown.text}</span>}
        {!browse && <ProvisionalTag on={n.verdict?.provisional} structureOk={n.verdict?.structure_ok} />}
      </div>
      <div className="meta">
        {n.verdict?.source ? `출처 ${SOURCE[s(n.verdict.source)] ?? s(n.verdict.source)}` : "출처 미상"}
        {n.verdict?.deadline ? ` · 마감 ${s(n.verdict.deadline)}` : ""}
        {` · 수집 ${n.verdict?.fetched_at ? day(n.verdict.fetched_at) : "미상"}`}
        {n.verdict?.detail_url ? (
          <>
            {" · "}
            <a href={safeUrl(n.verdict.detail_url)} target="_blank" rel="noreferrer">
              공고 원문
            </a>
          </>
        ) : null}
        {showLink && (
          <>
            {" · "}
            <a href={`/notices/${encodeURIComponent(n.id)}`}>상세·경로 보기</a>
          </>
        )}
      </div>
      {n.verdict && <PastYearNote title={s(n.verdict.title)} deadline={s(n.verdict.deadline)} />}
      {n.verdict?.maybe_other_region ? <MaybeRegionNote sido={s(n.verdict.maybe_other_region)} /> : null}
      {onAsk && (
        <div className="row">
          <button type="button" onClick={() => onAsk(n.id, s(n.verdict?.title) || n.id)} title="다음 질문을 이 공고에 대해 묻습니다">
            이 공고에 질문
          </button>
        </div>
      )}
      {!browse && ((n.verdict?.reasons as string[] | undefined) ?? []).length > 0 && (
        <ul>
          {(n.verdict!.reasons as string[]).map((r, i) => (
            <li key={i}>
              <span title={r}>{reasonLabel(r) || reasonText(r) || "확인이 필요한 조건이 있음"}</span>
            </li>
          ))}
        </ul>
      )}
      {n.unparsed.length > 0 && (
        // 원문이 길어 기본은 접어 둔다. 답의 번호를 눌러 이 안의 구역으로 가면 펼친다
        <details className="unparsed" open={n.unparsed.some((c) => c.chunk_id === hit) || undefined}>
          <summary>
            <strong>{browse ? "신청 자격 원문" : "자동으로 해석하지 못한 자격 요건 원문"}</strong> <span className="muted">({n.unparsed.length}곳, 눌러서 보기)</span>
          </summary>
          <div className="muted">
            {browse
              ? "공고에 적힌 신청 자격입니다. 내 조건을 넣으면 신청할 수 있는지 따져 드립니다."
              : <>이 요건이 있어 &lsquo;조건 충족&rsquo;으로 안내하지 않습니다. 아래 원문을 직접 확인해 주세요(판정에는 쓰지 않았습니다).</>}
          </div>
          <ol className="chunks">
            {n.unparsed.map((c) => (
              <li key={c.chunk_id} id={chunkDom(turnKey, c.chunk_id)} className={`chunk${hit === c.chunk_id ? " hit" : ""}`}>
                <div className="meta">
                  <span className="cite static">{c.n}</span> {s(c.label) || sectionLabel(c.section)}
                </div>
                <div className="chunk-text">{unescapeMd(s(c.text))}</div>
              </li>
            ))}
          </ol>
        </details>
      )}
      {n.requirements.length > 0 && <RequirementTable rows={n.requirements} />}
      {n.paths.map((p) => (
        <div className="chain" key={`p-${s(p.cond_id)}`}>
          지역 경로({p.source === "neo4j" ? "그래프" : "평가기"}):{" "}
          {p.reached ? (
            ((p.nodes as { name?: string | null }[]) ?? [])
              .map((x) => placeName(x.name))
              .filter(Boolean)
              .map((name, i) => (
                <span key={i}>
                  {i > 0 && " → "}
                  <code>{name}</code>
                </span>
              ))
          ) : (
            <span className="muted">사용자 지역에서 조건 지역({placeName(p.target_name) || "공고 지역"})으로 가는 경로 없음</span>
          )}
        </div>
      ))}
      {uniqueDefinitions(n.definitions).map((d, i) => (
        <DefinitionLine key={i} d={d} />
      ))}
    </section>
  );
}

export function RequirementTable({ rows }: { rows: AgentEvent[] }) {
  return (
    <table>
      <thead>
        <tr>
          <th>요건</th>
          <th>상태</th>
          <th>사유</th>
          <th>공고 근거</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={`${s(r.cond_id)}-${i}`}>
            <td>
              {attrLabel(r.attribute)}
              <span className="muted"> ({r.strength === "soft" ? "참고" : "필수"})</span>
            </td>
            <td>
              <span className={`badge ${s(r.status)}`}>{STATUS[s(r.status)] ?? s(r.status)}</span>
            </td>
            <td>{condReason(r.reason)}</td>
            <td className="muted">
              <EvidenceCell text={s(r.evidence)} empty="원문 근거 없음" />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function lawLabel(d: AgentEvent) {
  return lawArticleLabel(s(d.law), s(d.article_no), s(d.article_title));
}

/** 조건마다 같은 정의가 딸려 와 같은 줄이 되풀이됐다. 용어와 조문이 같으면 한 번만 보인다 */
export function uniqueDefinitions(defs: AgentEvent[]): AgentEvent[] {
  const seen = new Set<string>();
  return defs.filter((d) => {
    const key = `${s(d.term)}|${lawLabel(d)}`;
    return !seen.has(key) && !!seen.add(key);
  });
}

function DefinitionLine({ d }: { d: AgentEvent }) {
  return (
    <div className="chain">
      정의: <code>{s(d.term)}</code> →{" "}
      {d.broken || !d.law ? (
        <span className="muted">법령 원문 확인 필요(미보유)</span>
      ) : (
        <a href={safeUrl(d.law_url)} target="_blank" rel="noreferrer">
          {lawLabel(d)}
        </a>
      )}
      {d.needs_review ? <span className="muted"> · 검수 전</span> : null}
    </div>
  );
}

function DefinitionCard({ d }: { d: AgentEvent }) {
  return (
    <section className="panel">
      <div className="card-head">
        <h2>용어 정의: {s(d.term)}</h2>
        {d.needs_review ? <span className="badge UNKNOWN">검수 전</span> : null}
      </div>
      {d.text ? <div className="answer">{s(d.text)}</div> : null}
      <div className="meta">
        근거:{" "}
        {d.broken || !d.law ? (
          "법령 원문 확인 필요(미보유)"
        ) : d.law_url ? (
          <a href={safeUrl(d.law_url)} target="_blank" rel="noreferrer">
            {lawLabel(d)}
          </a>
        ) : (
          lawLabel(d)
        )}
      </div>
    </section>
  );
}
