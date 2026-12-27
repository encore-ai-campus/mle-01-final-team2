// 로컬 전체 연결 시험(npm run e2e:live). 브라우저 → Next → FastAPI → 검색 색인·Neo4j·9B를 모두 진짜로 쓴다.
// 키가 필요해 GitHub에서는 돌리지 않는다. 준비: docs/evaluation/EVAL_브라우저E2E_20261227.md
import { defineConfig, devices } from "@playwright/test";

const WEB = "http://localhost:3107";
const API = "http://localhost:8107";

const RUN = process.env.E2E_RUN ? `-${process.env.E2E_RUN}` : ""; // 여러 번 잴 때 회차별로 결과를 나눈다

export default defineConfig({
  testDir: "./e2e/live",
  outputDir: `./e2e/results/live${RUN}`,
  retries: 0,
  workers: 2, // 9B 동시 요청 상한(2개)과 같게 둔다
  fullyParallel: true,
  timeout: 120_000,
  expect: { timeout: 20_000 },
  reporter: [["list"], ["json", { outputFile: `e2e/results/live${RUN}.json` }]],
  use: { ...devices["Desktop Chrome"], baseURL: WEB, locale: "ko-KR", timezoneId: "Asia/Seoul", trace: "retain-on-failure" },
  webServer: [
    { name: "api", command: "node e2e/live/start-api.mjs", url: `${API}/health/ready`, reuseExistingServer: false, timeout: 120_000, env: { E2E_API_PORT: "8107" } },
    { name: "web", command: "npx next start -p 3107", url: WEB, reuseExistingServer: false, timeout: 60_000, env: { API_BASE_URL: API, NEXT_TELEMETRY_DISABLED: "1" } },
  ],
});
