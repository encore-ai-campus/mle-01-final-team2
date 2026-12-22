// 브라우저 → Next /api/eligibility → Python API POST /api/eligibility(규칙 판정, 모델 없음). JSON을 그대로 중계한다.
import { LIMITS_MS, proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_BODY = 16_000;

export async function POST(req: Request): Promise<Response> {
  return proxyJsonPost("/api/eligibility", req, MAX_BODY, { limitMs: LIMITS_MS.write });
}
