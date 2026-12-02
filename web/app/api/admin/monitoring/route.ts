import { proxyAdmin } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 관리자 모니터링 요약(요청 수·오류율·지연·판정 수·데이터 신선도·LLM 차단기·Grafana 링크). /admin/monitoring이 쓴다.
export async function GET(req: Request): Promise<Response> {
  return proxyAdmin("/api/admin/monitoring", req);
}
