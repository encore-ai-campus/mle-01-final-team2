"use client";
// 홈 화면 관계 그래프(2026-12-14): 공고 · 기관 · 신청 대상 · 지역 · 법령이 어떻게 이어지는지 힘 기반 레이아웃으로 보인다.
// 라이브러리: react-force-graph-2d(캔버스, d3-force 엔진). 노드를 끌면 놓았을 때 용수철처럼 제자리로 돌아가고(고정하지 않는다),
// 휠·두 손가락으로 확대·축소, 빈 곳을 끌면 화면 이동. 링크 위를 흐르는 점과 허브 노드의 숨 쉬는 테두리가 은은한 움직임이다.
// 동작 줄이기(prefers-reduced-motion)면 움직임을 끄고, 화면 밖으로 나가면 그리기를 멈춘다(성능).
// 데이터: public/home-graph.json(tools/build_home_graph.py, data/graph 적재 파일에서 고른 샘플). 로그인 없이 보인다.
// 이 파일은 window·canvas를 쓰므로 홈(app/page.tsx)에서 next/dynamic(ssr:false)으로 불러온다.
import Link from "next/link";
import { useRouter } from "next/navigation";
import ForceGraph2D, { type ForceGraphMethods, type LinkObject, type NodeObject } from "react-force-graph-2d";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { endId, filterGraph, KINDS, kindColor, kindLabel, neighbors, nodeRadius, showLabel, type GNode, type HomeGraphData, type Kind } from "@/lib/homeGraph";

type N = NodeObject<GNode>;
type L = LinkObject<GNode, { kind: string }>;

const LINK_DIST: Record<string, number> = { ANNOUNCED_BY: 18, FOR: 58, IN_REGION: 52, DEFINED_IN: 40, IS_A: 30 };

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const on = () => setReduced(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return reduced;
}

// 가운데로 살짝 당기는 힘(종류별 세기). 동떨어진 갈래가 화면 밖으로 흩어지지 않게 한다
function gravity(strength: (n: N) => number) {
  let nodes: N[] = [];
  const f = (alpha: number) => {
    for (const n of nodes) {
      const k = strength(n) * alpha;
      n.vx = (n.vx ?? 0) - (n.x ?? 0) * k;
      n.vy = (n.vy ?? 0) - (n.y ?? 0) * k;
    }
  };
  f.initialize = (ns: N[]) => {
    nodes = ns;
  };
  return f;
}

// 노드가 겹치지 않게 미는 가벼운 충돌(130개라 전부 비교해도 싸다)
function collide(radius: (n: N) => number) {
  let nodes: N[] = [];
  const f = () => {
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        const dx = (b.x ?? 0) - (a.x ?? 0), dy = (b.y ?? 0) - (a.y ?? 0);
        const min = radius(a) + radius(b) + 2;
        const d2 = dx * dx + dy * dy;
        if (d2 >= min * min || d2 === 0) continue;
        const d = Math.sqrt(d2), push = ((min - d) / d) * 0.5;
        a.vx = (a.vx ?? 0) - dx * push;
        a.vy = (a.vy ?? 0) - dy * push;
        b.vx = (b.vx ?? 0) + dx * push;
        b.vy = (b.vy ?? 0) + dy * push;
      }
    }
  };
  f.initialize = (ns: N[]) => {
    nodes = ns;
  };
  return f;
}

function hash01(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return ((h >>> 0) % 1000) / 1000;
}

function withAlpha(hex: string, a: number): string {
  const n = Number.parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

export default function HomeGraph() {
  const router = useRouter();
  const reduced = usePrefersReducedMotion();
  const wrapRef = useRef<HTMLDivElement>(null);
  const fgRef = useRef<ForceGraphMethods<N, L> | undefined>(undefined);
  const [raw, setRaw] = useState<HomeGraphData | null>(null);
  const [failed, setFailed] = useState(false);
  const [size, setSize] = useState({ w: 0, h: 460 });
  const [hidden, setHidden] = useState<Set<Kind>>(new Set());
  const [hover, setHover] = useState<N | null>(null);
  const [picked, setPicked] = useState<N | null>(null);
  const labelBoxes = useRef<[number, number, number, number][]>([]); // 이번 그림에 그린 이름표 자리(겹치면 건너뛴다)
  const touched = useRef(false); // 사용자가 끌거나 확대했으면 자동 맞춤을 멈춘다

  useEffect(() => {
    let alive = true;
    fetch("/home-graph.json")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((d: HomeGraphData) => alive && setRaw(d))
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, []);

  // 너비는 감싼 상자를 따른다. 좁은 화면은 높이를 줄인다
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => {
      const w = Math.round(e.contentRect.width);
      setSize({ w, h: w < 640 ? 380 : 500 });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // 화면 밖이면 그리기를 멈춘다
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => {
      const fg = fgRef.current;
      if (!fg) return;
      if (e.isIntersecting) fg.resumeAnimation();
      else fg.pauseAnimation();
    });
    io.observe(el);
    return () => io.disconnect();
  }, [raw]);

  const fitPad = size.w < 640 ? 44 : 26; // 이름표가 가장자리에서 잘리지 않게
  // 엔진이 노드·링크 객체를 고쳐 쓰므로 복사해서 넘긴다. 종류를 숨기면 새로 만든다
  const data = useMemo(() => {
    if (!raw) return { nodes: [] as N[], links: [] as L[] };
    const g = filterGraph(raw, hidden);
    return { nodes: g.nodes.map((n) => ({ ...n })) as N[], links: g.links.map((l) => ({ ...l })) as L[] };
  }, [raw, hidden]);
  const { adj, degree } = useMemo(() => neighbors(raw?.links ?? []), [raw]);

  // 링크 길이·밀어내는 힘을 종류에 맞춘다
  useEffect(() => {
    const fg = fgRef.current;
    if (!fg || data.nodes.length === 0) return;
    const link = fg.d3Force("link");
    link?.distance?.((l: L) => LINK_DIST[l.kind] ?? 36);
    link?.strength?.((l: L) => (l.kind === "ANNOUNCED_BY" ? 0.9 : 0.35));
    fg.d3Force("charge")?.strength?.((n: N) => (n.kind === "notice" || n.kind === "org" ? -30 : -170));
    fg.d3Force("gravity", gravity((n) => (n.kind === "law" ? 0.02 : n.kind === "notice" || n.kind === "org" ? 0.035 : 0.05)));
    fg.d3Force("collide", collide((n) => nodeRadius(n.kind as Kind, degree.get(String(n.id)) ?? 0)));
    fg.d3ReheatSimulation();
    // 엔진이 멈추기 전에도 한 번 화면에 맞춘다(첫 인상)
    const t = window.setTimeout(() => !touched.current && fgRef.current?.zoomToFit(700, fitPad), 1600);
    return () => window.clearTimeout(t);
  }, [data, size.w, degree]);

  const focus = hover ?? picked;
  const focusId = focus?.id != null ? String(focus.id) : "";
  const isLit = useCallback(
    (id: string) => !focusId || id === focusId || (adj.get(focusId)?.has(id) ?? false),
    [focusId, adj],
  );
  const linkLit = useCallback((l: L) => !!focusId && (endId(l.source) === focusId || endId(l.target) === focusId), [focusId]);

  const drawNode = useCallback(
    (node: N, ctx: CanvasRenderingContext2D, scale: number) => {
      const id = String(node.id);
      const kind = node.kind as Kind;
      const color = kindColor(kind);
      const r = nodeRadius(kind, degree.get(id) ?? 0);
      const lit = isLit(id);
      const x = node.x ?? 0, y = node.y ?? 0;
      ctx.globalAlpha = lit ? 1 : 0.14;
      // 허브(대상·지역·법령)는 숨 쉬듯 커졌다 작아지는 테두리
      if (!reduced && kind !== "notice" && kind !== "org") {
        const t = performance.now() / 900 + hash01(id) * Math.PI * 2;
        ctx.beginPath();
        ctx.arc(x, y, r * (1.55 + 0.22 * Math.sin(t)), 0, 2 * Math.PI);
        ctx.fillStyle = withAlpha(color, 0.12);
        ctx.fill();
      }
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 2 * Math.PI);
      ctx.fillStyle = color;
      ctx.fill();
      if (id === focusId) {
        // 고른 노드: 흰 틈 + 진한 고리(남색 기관 노드 위에서도 보이게 바깥에 그린다)
        ctx.beginPath();
        ctx.arc(x, y, r + 2.5 / scale, 0, 2 * Math.PI);
        ctx.lineWidth = 2 / scale;
        ctx.strokeStyle = "#191f28";
        ctx.stroke();
      }
      if (showLabel(kind, scale, id === focusId || (!!focusId && lit))) {
        const fs = Math.max(10 / scale, Math.min(13, 11 / scale) * (kind === "law" ? 1.1 : 1));
        ctx.font = `${kind === "notice" || kind === "org" ? 500 : 700} ${fs}px Pretendard, "Noto Sans KR", system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        const full = String(node.label ?? "");
        const focused = id === focusId || (!!focusId && lit);
        // 긴 법령 이름은 줄여 쓰고, 앞서 그린 이름표와 겹치면 건너뛴다(2026-12-15: 위쪽 이름이 서로 겹쳐 읽을 수 없었다)
        const label = !focused && full.length > 12 ? `${full.slice(0, 11)}…` : full;
        const w = ctx.measureText(label).width;
        const box: [number, number, number, number] = [x - w / 2, y + r + 2 / scale, x + w / 2, y + r + 2 / scale + fs];
        const hit = labelBoxes.current.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]);
        if (hit && !focused) {
          ctx.globalAlpha = 1;
          return;
        }
        labelBoxes.current.push(box);
        ctx.lineWidth = 3 / scale;
        ctx.strokeStyle = "rgba(255,255,255,0.92)";
        ctx.strokeText(label, x, y + r + 2 / scale);
        ctx.fillStyle = "#191f28";
        ctx.fillText(label, x, y + r + 2 / scale);
      }
      ctx.globalAlpha = 1;
    },
    [degree, focusId, isLit, reduced],
  );

  const paintArea = useCallback(
    (node: N, color: string, ctx: CanvasRenderingContext2D) => {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(node.x ?? 0, node.y ?? 0, nodeRadius(node.kind as Kind, degree.get(String(node.id)) ?? 0) + 3, 0, 2 * Math.PI);
      ctx.fill();
    },
    [degree],
  );

  const zoomBy = (k: number) => {
    const fg = fgRef.current;
    if (fg) fg.zoom(fg.zoom() * k, 300);
  };
  const toggleKind = (k: Kind) =>
    setHidden((h) => {
      const next = new Set(h);
      if (next.has(k)) next.delete(k);
      else if (KINDS.length - next.size > 1) next.add(k); // 다 숨기지는 않는다
      return next;
    });

  const info = focus as (N & GNode) | null;
  const infoLinks = info ? (adj.get(String(info.id))?.size ?? 0) : 0;

  return (
    <div className="hg">
      <div className="hg-legend" role="group" aria-label="종류 보이기·숨기기">
        {KINDS.map((k) => (
          <button
            key={k.kind}
            type="button"
            className={`hg-chip${hidden.has(k.kind) ? " off" : ""}`}
            aria-pressed={!hidden.has(k.kind)}
            onClick={() => toggleKind(k.kind)}
          >
            <span className="hg-dot" style={{ background: k.color }} aria-hidden="true" />
            {k.label}
            {raw?.counts?.[k.kind] != null ? <small>{raw.counts[k.kind]}</small> : null}
          </button>
        ))}
      </div>
      <div
        className="hg-stage"
        ref={wrapRef}
        style={{ height: size.h }}
        onPointerDown={() => (touched.current = true)}
        onWheel={() => (touched.current = true)}
      >
        {failed ? (
          <div className="hg-empty">그래프를 불러오지 못했습니다.</div>
        ) : !raw || size.w === 0 ? (
          <div className="hg-empty">그래프를 그리는 중…</div>
        ) : (
          <ForceGraph2D<GNode, { kind: string }>
            ref={fgRef}
            graphData={data}
            width={size.w}
            height={size.h}
            backgroundColor="rgba(0,0,0,0)"
            nodeId="id"
            nodeLabel={(n) => `${kindLabel(n.kind as Kind)} · ${n.title ?? n.label}`}
            nodeCanvasObject={drawNode}
            onRenderFramePre={() => {
              labelBoxes.current = [];
            }}
            nodePointerAreaPaint={paintArea}
            linkColor={(l) => (linkLit(l) ? withAlpha(kindColor((l.source as N)?.kind ?? "notice"), 0.85) : focusId ? "rgba(120,130,145,0.08)" : "rgba(120,130,145,0.28)")}
            linkWidth={(l) => (linkLit(l) ? 1.8 : 0.7)}
            linkLineDash={(l) => (l.kind === "IS_A" ? [3, 2] : null)}
            linkDirectionalParticles={(l) => (reduced ? 0 : linkLit(l) ? 3 : l.kind === "DEFINED_IN" || l.kind === "FOR" ? 1 : 0)}
            linkDirectionalParticleSpeed={(l) => (linkLit(l) ? 0.009 : 0.0035)}
            linkDirectionalParticleWidth={(l) => (linkLit(l) ? 2.6 : 1.4)}
            linkDirectionalParticleColor={(l) => withAlpha(kindColor((l.source as N)?.kind ?? "notice"), 0.7)}
            autoPauseRedraw={reduced}
            d3VelocityDecay={0.32}
            cooldownTime={reduced ? 2500 : 9000}
            warmupTicks={reduced ? 120 : 30}
            minZoom={0.4}
            maxZoom={8}
            onEngineStop={() => {
              if (!touched.current) fgRef.current?.zoomToFit(600, fitPad);
            }}
            onNodeHover={(n) => {
              setHover(n ?? null);
              if (wrapRef.current) wrapRef.current.style.cursor = n ? "pointer" : "grab";
            }}
            onNodeClick={(n) => {
              if (n.kind === "notice" && picked?.id === n.id) {
                router.push(`/notices/${encodeURIComponent(String(n.id))}`);
                return;
              }
              setPicked(n);
              fgRef.current?.centerAt(n.x, n.y, 500);
            }}
            onBackgroundClick={() => setPicked(null)}
          />
        )}
        <div className="hg-tools" role="group" aria-label="그래프 확대·축소">
          <button type="button" onClick={() => zoomBy(1.4)} aria-label="확대">
            +
          </button>
          <button type="button" onClick={() => zoomBy(1 / 1.4)} aria-label="축소">
            −
          </button>
          <button type="button" onClick={() => fgRef.current?.zoomToFit(500, fitPad)} aria-label="전체 보기">
            ⤢
          </button>
          <button type="button" onClick={() => fgRef.current?.d3ReheatSimulation()} aria-label="다시 배치">
            ↻
          </button>
        </div>
        {info && (
          <div className="hg-info" aria-live="polite">
            <span className="hg-info-kind" style={{ color: kindColor(info.kind) }}>
              {kindLabel(info.kind)}
            </span>
            <strong>{info.title ?? info.label}</strong>
            <span className="muted">
              이어진 항목 {infoLinks}개{info.deadline ? ` · 마감 ${info.deadline}` : ""}
              {info.doc_kind ? ` · ${info.doc_kind}` : ""}
            </span>
            {info.kind === "notice" && picked?.id === info.id ? (
              <Link href={`/notices/${encodeURIComponent(String(info.id))}`}>공고 보기 →</Link>
            ) : null}
          </div>
        )}
      </div>
      <p className="muted hg-help">
        동그라미를 누르면 이어진 관계만 밝게 보이고, 공고는 한 번 더 누르면 상세로 갑니다. 확대하면 가려진 이름도 보입니다.
        {raw?.built_from ? ` 관계를 보여 주려고 고른 예시 공고입니다(${raw.built_from.replace(/^data\/graph \((.*)\)$/, "$1")} 기준). 최신 공고는 공고 찾기에서 보세요.` : ""}
      </p>
    </div>
  );
}
