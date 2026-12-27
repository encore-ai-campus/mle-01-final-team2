// 자동 시험용 작은 묶음(npm run e2e:mock). 웹은 진짜 빌드, API 자리는 가짜 서버다. 비밀값 없이 GitHub에서 돈다.
// GraphRAG·모델·DB까지 보는 시험은 playwright.config.live.ts, 운영 화면 확인은 playwright.config.prod.ts.
import { defineConfig, devices } from "@playwright/test";

const WEB = "http://localhost:3107";
const API = "http://localhost:8107";

const RUN = process.env.E2E_RUN ? `-${process.env.E2E_RUN}` : ""; // 여러 번 잴 때 회차별로 결과를 나눈다

export default defineConfig({
  testDir: "./e2e/mock",
  outputDir: `./e2e/results/mock${RUN}`,
  forbidOnly: !!process.env.CI,
  retries: 0, // 한 번 실패도 숨기지 않는다
  workers: 2,
  fullyParallel: true,
  timeout: 30_000,
  reporter: [["list"], ["json", { outputFile: `e2e/results/mock${RUN}.json` }]],
  use: { ...devices["Desktop Chrome"], baseURL: WEB, locale: "ko-KR", timezoneId: "Asia/Seoul", trace: "retain-on-failure" },
  webServer: [
    { name: "fake-api", command: "node e2e/mock/fake-api.mjs", url: `${API}/health`, reuseExistingServer: false, env: { FAKE_API_PORT: "8107" } },
    { name: "web", command: "npx next start -p 3107", url: WEB, reuseExistingServer: false, timeout: 60_000, env: { API_BASE_URL: API, NEXT_TELEMETRY_DISABLED: "1" } },
  ],
});
