// 브라우저 → Next /api/applications/draft → Python API(신청서 초안: 규칙 → 모델 교정 → 코드 검증). 저장하지 않는다. 로그인 필요.
import { proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 300; // 초. Vercel 기본값과 같다. LIMITS_MS.long이 이 안에서 먼저 끝난다

export async function POST(req: Request): Promise<Response> {
  return proxyJsonPost("/api/applications/draft", req, 300_000);
}
