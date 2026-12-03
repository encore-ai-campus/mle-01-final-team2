import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 계정에 저장한 내 기업 조건 읽기(GET)·저장(PUT)·지우기(DELETE). 사용자 결정(2026-12-03, 팀 검토 전)
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/me/condition", req);
}

export async function PUT(req: Request): Promise<Response> {
  return proxyUser("/api/me/condition", req);
}

export async function DELETE(req: Request): Promise<Response> {
  return proxyUser("/api/me/condition", req);
}
