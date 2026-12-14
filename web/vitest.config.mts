// 웹 단위 시험(vitest). 브라우저 없이 node에서 돌고, '@/...' 경로는 tsconfig와 같게 web/를 가리킨다.
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  esbuild: { jsx: "automatic" }, // 컴포넌트 시험(2026-12-14): Next와 같은 자동 JSX 변환
  resolve: { alias: { "@": dirname(fileURLToPath(import.meta.url)) } },
  test: { environment: "node", include: ["tests/**/*.test.ts"] },
});
