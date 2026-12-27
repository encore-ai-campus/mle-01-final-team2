import { LIMITS_MS, proxyJsonPost } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 회사명 → 공개된 법인 정보 후보. 저장하지 않는다. 회사명이 주소 기록에 남지 않게 POST로 보낸다
export async function POST(req: Request): Promise<Response> {
  return proxyJsonPost("/api/company-info/search", req, 500, { limitMs: LIMITS_MS.read });
}
