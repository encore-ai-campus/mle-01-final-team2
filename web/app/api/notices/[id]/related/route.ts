// 브라우저 → Next /api/notices/{id}/related → Python API GET /api/notices/{id}/related(같은 묶음 후보 공고). 백엔드가 아직 없으면 404가 그대로 간다.
import { badId, pathId, proxyGet } from "@/lib/upstream";

export const dynamic = "force-dynamic";

export async function GET(req: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const seg = pathId((await params).id);
  if (!seg) return badId();
  return proxyGet(`/api/notices/${seg}/related`, req, ["limit"]);
}
