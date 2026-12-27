import { proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";

export async function GET(req: Request): Promise<Response> {
  return proxyAdmin("/api/admin/audit-logs", req, ["from", "to", "action", "allowed", "actor", "offset", "limit"]);
}
