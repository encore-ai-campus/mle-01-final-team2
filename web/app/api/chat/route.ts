// 브라우저 → Next /api/chat → Python API POST /api/chat(SSE). 응답 본문을 버퍼링 없이 그대로 흘려보낸다.
// 제한 시간과 그 근거는 lib/chatStream.ts. 답변 도중 멈추거나 끊기면 error 이벤트를 하나 붙이고 끝낸다(받은 판정은 화면에 남는다).
import { watchSilence } from "@/lib/chatStream";
import { API_BASE_URL, authHeader, degraded } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 300; // 초. Vercel 기본값과 같다

const MAX_BODY = 16_000;
const SLOW = "답변이 너무 늦어 기다리기를 멈췄습니다. 잠시 뒤 다시 시도해 주세요.";
const BROKEN = "답변을 받는 중에 서버와 연결이 끊겼습니다. 잠시 뒤 다시 시도해 주세요.";

export async function POST(req: Request): Promise<Response> {
  const body = await req.text();
  if (body.length > MAX_BODY) return Response.json({ error: { code: "TOO_LARGE", message: "요청이 너무 깁니다." } }, { status: 413 });

  const ctl = new AbortController(); // 시간 초과. 사용자 취소(req.signal)와 따로 둔다
  const watch = watchSilence(() => ctl.abort());
  const signal = AbortSignal.any([req.signal, ctl.signal]); // 사용자가 화면을 떠나면 API 호출도 끊는다
  try {
    const upstream = await fetch(`${API_BASE_URL}/api/chat`, {
      method: "POST",
      headers: { ...authHeader(req), "content-type": "application/json", accept: "text/event-stream" },
      body,
      cache: "no-store",
      signal,
    });
    const type = upstream.headers.get("content-type") ?? "";
    if (!upstream.ok || !upstream.body) {
      const text = await upstream.text();
      watch.stop();
      if (upstream.status >= 502 && !type.includes("json")) return degraded(undefined, upstream.status);
      return new Response(text, { status: upstream.status, headers: { "content-type": type || "application/json" } });
    }
    return new Response(relay(upstream.body.getReader(), watch, ctl.signal), {
      headers: { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache, no-transform", "x-accel-buffering": "no" },
    });
  } catch {
    watch.stop();
    if (req.signal.aborted) return new Response(null, { status: 499 });
    return ctl.signal.aborted ? degraded(SLOW, 504, "UPSTREAM_TIMEOUT") : degraded();
  }
}

function relay(reader: ReadableStreamDefaultReader<Uint8Array>, watch: ReturnType<typeof watchSilence>, timedOut: AbortSignal): ReadableStream<Uint8Array> {
  return new ReadableStream({
    async pull(out) {
      try {
        const { value, done } = await reader.read();
        if (done) {
          watch.stop();
          return out.close();
        }
        watch.heard();
        out.enqueue(value);
      } catch {
        watch.stop();
        const late = timedOut.aborted;
        const e = { type: "error", code: late ? "UPSTREAM_TIMEOUT" : "UPSTREAM_BROKEN", message: late ? SLOW : BROKEN };
        // 잘린 이벤트 조각과 섞이지 않게 빈 줄로 먼저 끊는다
        out.enqueue(new TextEncoder().encode(`\n\ndata: ${JSON.stringify(e)}\n\n`));
        out.close();
      }
    },
    cancel(reason) {
      watch.stop();
      return reader.cancel(reason);
    },
  });
}
