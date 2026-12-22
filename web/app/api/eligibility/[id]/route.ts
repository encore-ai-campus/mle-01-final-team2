// 브라우저 → Next /api/eligibility/{id} → Python API POST /api/eligibility/{id}(E-02 조건별 검증표, 모델 없음).
import { badId, LIMITS_MS, pathId, proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_BODY = 16_000;

export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const seg = pathId((await params).id);
  if (!seg) return badId();
  return proxyJsonPost(`/api/eligibility/${seg}`, req, MAX_BODY, { limitMs: LIMITS_MS.write });
}
