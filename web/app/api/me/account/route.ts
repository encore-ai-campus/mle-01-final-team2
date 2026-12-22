import { LIMITS_MS, proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";
export const maxDuration = 300; // 서류 파일을 모두 지운 뒤 계정을 지워 오래 걸릴 수 있다(요청마다 15초 × 여러 번)

// 회원 탈퇴(DELETE). 본문 {"confirm":"탈퇴"}. 사용자 결정(2026-12-04, 팀 검토 전)
export async function DELETE(req: Request): Promise<Response> {
  return proxyUser("/api/me/account", req, LIMITS_MS.long);
}
