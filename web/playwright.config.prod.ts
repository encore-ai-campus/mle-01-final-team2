// 운영 화면 읽기 전용 확인(npm run e2e:prod). 로그인하지 않고 화면이 열리는지만 본다. 직접 실행할 때만 돈다.
import { defineConfig, devices } from "@playwright/test";

const RUN = process.env.E2E_RUN ? `-${process.env.E2E_RUN}` : ""; // 여러 번 잴 때 회차별로 결과를 나눈다

export default defineConfig({
  testDir: "./e2e/prod",
  outputDir: `./e2e/results/prod${RUN}`,
  retries: 0,
  workers: 1,
  timeout: 45_000,
  expect: { timeout: 15_000 },
  reporter: [["list"], ["json", { outputFile: `e2e/results/prod${RUN}.json` }]],
  use: { ...devices["Desktop Chrome"], baseURL: "https://www.jiwongak.site", locale: "ko-KR", timezoneId: "Asia/Seoul", trace: "retain-on-failure" },
});
