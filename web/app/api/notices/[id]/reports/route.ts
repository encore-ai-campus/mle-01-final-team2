// 브라우저 → Next /api/notices/{id}/reports → Python API POST /api/notices/{id}/reports(EX-03 오류 제보, 임시 저장 R-1).
import { badId, LIMITS_MS, pathId, proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_BODY = 4_000;

export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const seg = pathId((await params).id);
  if (!seg) return badId();
  return proxyJsonPost(`/api/notices/${seg}/reports`, req, MAX_BODY, { limitMs: LIMITS_MS.write, write: true });
}
