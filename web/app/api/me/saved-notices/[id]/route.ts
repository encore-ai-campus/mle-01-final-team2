import { badId, pathId, proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };
const path = async ({ params }: Ctx) => {
  const seg = pathId((await params).id);
  return seg ? `/api/me/saved-notices/${seg}` : null;
};

// 관심 공고에 넣기(PUT)·빼기(DELETE)
export async function PUT(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}

export async function DELETE(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}
