import { badId, pathId, proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ id: string }> };

// 오류 제보 처리 상태 바꾸기(관리자). PATCH 본문 {status, note}을 그대로 넘긴다
export async function PATCH(req: Request, ctx: Ctx): Promise<Response> {
  const { id } = await ctx.params;
  const seg = pathId(id);
  if (!seg) return badId();
  return proxyAdmin(`/api/admin/reports/${seg}`, req);
}
