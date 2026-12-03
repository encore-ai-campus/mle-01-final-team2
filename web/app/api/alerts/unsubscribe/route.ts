import { API_BASE_URL, degraded } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 메일 알림 수신 거부(로그인 없이). 사용자 결정(2026-12-03, 팀 검토 전)
// - 웹 /unsubscribe 화면의 단추와 메일 프로그램의 "구독 취소"(RFC 8058 List-Unsubscribe-Post)가 이 주소로 POST한다.
// - 토큰(t) 하나만 넘긴다. 본문·쿠키·다른 헤더는 넘기지 않는다. 서명 확인은 API(api/routers/unsubscribe.py)가 한다.
// - GET은 받지 않는다(메일 보안 검사기가 링크를 미리 열어도 알림이 꺼지지 않게).
const TOKEN_RE = /^[0-9a-f-]{36}\.[A-Za-z0-9_-]{10,40}$|^preview$/;

export async function POST(req: Request): Promise<Response> {
  const t = new URL(req.url).searchParams.get("t") ?? "";
  if (!TOKEN_RE.test(t)) {
    return Response.json(
      { error: { code: "INVALID_UNSUBSCRIBE_LINK", message: "수신 거부 링크가 올바르지 않습니다. 지원각 마이페이지에서 알림을 끌 수 있습니다." } },
      { status: 400 },
    );
  }
  try {
    const r = await fetch(`${API_BASE_URL}/api/alerts/unsubscribe?t=${encodeURIComponent(t)}`, {
      method: "POST",
      cache: "no-store",
      signal: req.signal,
    });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json" } });
  } catch {
    return degraded();
  }
}
