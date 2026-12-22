import type { NextConfig } from "next";

// 보안 헤더(보안 점검 2026-12-02, docs/reviews/SECURITY_점검보고서_v0.1.md). 모든 페이지·API 중계 응답에 붙인다.
// CSP는 깨질 위험이 없는 지시만 둔다: 다른 사이트가 이 화면을 틀(iframe)에 넣지 못하게, <base>·플러그인·외부 폼 전송을 막는다.
// script-src·connect-src까지 좁히는 일(Next 인라인 스크립트 nonce, Supabase 주소)은 권고로 남긴다. 사용자 결정(2026-12-02, 팀 검토 전)
const securityHeaders = [
  { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'; frame-src 'self' https://*.grafana.net" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Strict-Transport-Security", value: "max-age=31536000" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
];

// standalone: Docker 이미지에 node_modules 전체 대신 실행에 필요한 파일만 담는다.
const config: NextConfig = {
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default config;
