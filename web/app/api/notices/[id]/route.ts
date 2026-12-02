import { badId, pathId, proxyGet } from "@/lib/upstream";

export const dynamic = "force-dynamic";

export async function GET(req: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const seg = pathId((await params).id);
  if (!seg) return badId();
  return proxyGet(`/api/notices/${seg}`, req, []);
}
