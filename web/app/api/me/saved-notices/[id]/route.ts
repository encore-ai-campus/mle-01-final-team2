import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };
const path = async ({ params }: Ctx) => `/api/me/saved-notices/${encodeURIComponent(decodeURIComponent((await params).id))}`;

// 관심 공고에 넣기(PUT)·빼기(DELETE)
export async function PUT(req: Request, ctx: Ctx): Promise<Response> {
  return proxyUser(await path(ctx), req);
}

export async function DELETE(req: Request, ctx: Ctx): Promise<Response> {
  return proxyUser(await path(ctx), req);
}
