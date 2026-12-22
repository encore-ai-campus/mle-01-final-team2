import { LIMITS_MS, proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";
export const maxDuration = 300; // 검수 결과 전체를 내보내고 판정 엔진이 다시 읽는다

export async function POST(req: Request): Promise<Response> {
  return proxyAdmin("/api/admin/reviews/ingest", req, [], LIMITS_MS.long);
}
