import { badId, pathId, proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };
const path = async ({ params }: Ctx) => {
  const seg = pathId((await params).id);
  return seg ? `/api/admin/reviews/${seg}` : null;
};

export async function GET(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyAdmin(p, req) : badId();
}

export async function PUT(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyAdmin(p, req) : badId();
}
