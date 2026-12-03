import { badId, pathId, proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };
const path = async ({ params }: Ctx) => {
  const seg = pathId((await params).id);
  return seg ? `/api/me/chat-threads/${seg}` : null;
};

// 상담 이력 한 묶음 저장(PUT)·지우기(DELETE)
export async function PUT(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}

export async function DELETE(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}
