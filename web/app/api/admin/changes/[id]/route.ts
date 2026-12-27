import { badId, pathId, proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };

export async function GET(req: Request, { params }: Ctx): Promise<Response> {
  const seg = pathId((await params).id);
  return seg ? proxyAdmin(`/api/admin/changes/${seg}`, req, ["version"]) : badId();
}
