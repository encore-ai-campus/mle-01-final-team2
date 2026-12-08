// 브라우저 → Next /api/notices/{id}/forms → Python API N-04(공고가 요구하는 서류·초안을 쓸 수 있는 양식). 로그인 필요.
import { badId, pathId, proxyGet } from "@/lib/upstream";

export const dynamic = "force-dynamic";

export async function GET(req: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const seg = pathId((await params).id);
  return seg ? proxyGet(`/api/notices/${seg}/forms`, req, []) : badId();
}
