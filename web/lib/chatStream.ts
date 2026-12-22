// 채팅(SSE) 중계의 제한 시간. 일반 호출처럼 전체 시간만 보면 정상적인 긴 답변을 끊게 되어 '말이 없는 시간'을 본다. 2026-12-22.
//
// API(api/routers/chat.py)는 keep-alive를 보내지 않아, 모델을 기다리는 동안에는 느린 것과 멈춘 것이 똑같이 조용하다.
// 그래서 조용한 시간이 길어지면 GET /health(저장소·모델을 부르지 않는다)로 서버가 살아 있는지 따로 확인한다.
import { API_BASE_URL } from "@/lib/upstream";

export const CHAT_LIMITS_MS = {
  // 첫 응답·답변 도중 무응답: 모델 한 곳이 멈췄을 때 90초(deploy/docker-compose.yml VLLM_TIMEOUT_S), 답변 단계에서 두 곳을 이어 기다리면 180초 + 여유
  first: 200_000,
  idle: 200_000,
  total: 285_000, // 웹 함수 상한(maxDuration 300초)에 잘리기 전에 안내를 보내고 끝낸다
  probeAfter: 30_000, // 이만큼 조용하면 상태 확인을 시작한다(정상 답변 p95는 13~25초)
  probeEvery: 5_000,
  probe: 10_000,
};
const PROBE_FAILS = 2; // 연속으로 이만큼 실패하면 멈춘 것으로 본다(한 번은 순간적으로 바쁠 수 있다)

async function alive(): Promise<boolean> {
  try {
    const r = await fetch(`${API_BASE_URL}/health`, { cache: "no-store", signal: AbortSignal.timeout(CHAT_LIMITS_MS.probe) });
    await r.arrayBuffer();
    return r.ok;
  } catch {
    return false;
  }
}

/** 조용한 시간을 재다가 제한을 넘거나 서버가 멈춘 것이 확인되면 onTimeout을 한 번 부른다. */
export function watchSilence(onTimeout: () => void): { heard: () => void; stop: () => void } {
  let stopped = false;
  let round = 0;
  let quiet: ReturnType<typeof setTimeout> | undefined;
  let probe: ReturnType<typeof setTimeout> | undefined;
  const stop = () => {
    stopped = true;
    clearTimeout(quiet);
    clearTimeout(probe);
    clearTimeout(total);
  };
  const fire = () => {
    if (stopped) return;
    stop();
    onTimeout();
  };
  const listen = (limitMs: number) => {
    if (stopped) return;
    clearTimeout(quiet);
    clearTimeout(probe);
    const mine = ++round;
    let fails = 0;
    const check = async () => {
      const ok = await alive();
      if (stopped || mine !== round) return; // 그 사이 말이 들렸다
      fails = ok ? 0 : fails + 1;
      if (fails >= PROBE_FAILS) return fire();
      probe = setTimeout(check, CHAT_LIMITS_MS.probeEvery);
    };
    quiet = setTimeout(fire, limitMs);
    probe = setTimeout(check, CHAT_LIMITS_MS.probeAfter);
  };
  const total = setTimeout(fire, CHAT_LIMITS_MS.total);
  listen(CHAT_LIMITS_MS.first);
  return { heard: () => listen(CHAT_LIMITS_MS.idle), stop };
}
