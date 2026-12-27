import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 서비스 이용 동의 상태(GET)·동의(PUT). WBS F1.3
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/me/consents", req);
}

export async function PUT(req: Request): Promise<Response> {
  return proxyUser("/api/me/consents", req);
}
