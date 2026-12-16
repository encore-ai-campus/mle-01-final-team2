import { badId, pathId, proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };
const path = async ({ params }: Ctx) => {
  const seg = pathId((await params).id);
  return seg ? `/api/me/saved-notices/${seg}` : null;
};

// 관심 공고에 넣기(PUT)·빼기(DELETE)·단계와 메모 바꾸기(PATCH)
export async function PUT(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}

export async function DELETE(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}

// 신청 단계·메모 바꾸기(2026-12-16). 본문은 작아서(메모 300자) 그대로 넘긴다
export async function PATCH(req: Request, ctx: Ctx): Promise<Response> {
  const p = await path(ctx);
  return p ? proxyUser(p, req) : badId();
}
