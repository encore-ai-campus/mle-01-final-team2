// 브라우저 → Next → Python API POST /api/eligibility/next-question(답하면 '확인 필요'가 가장 많이 줄어드는 질문 하나, 모델 없음).
import { LIMITS_MS, proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_BODY = 16_000;

export async function POST(req: Request): Promise<Response> {
  return proxyJsonPost("/api/eligibility/next-question", req, MAX_BODY, { limitMs: LIMITS_MS.read });
}
