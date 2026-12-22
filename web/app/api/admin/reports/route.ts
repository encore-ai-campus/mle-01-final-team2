import { proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";

export async function GET(req: Request): Promise<Response> {
  return proxyAdmin("/api/admin/reports", req, ["notice_id", "kind", "status", "offset", "limit"]);
}
