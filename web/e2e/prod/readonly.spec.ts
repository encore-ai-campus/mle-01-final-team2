// 운영 화면이 로그아웃 상태에서 열리는지만 본다. 챗봇 질문·저장·판정 요청은 보내지 않는다.
import { expect, test as base } from "@playwright/test";

import { evidence, shot } from "../shared/ui";

// 화면이 스스로 보내는 것까지 포함해 GET·HEAD가 아닌 요청은 브라우저에서 끊는다
const test = base.extend<{ blocked: string[] }>({
  blocked: [
    async ({ page }, use) => {
      const blocked: string[] = [];
      await page.route("**/*", (route) => {
        const req = route.request();
        if (["GET", "HEAD"].includes(req.method())) return route.continue();
        blocked.push(`${req.method()} ${decodeURIComponent(new URL(req.url()).pathname)}`);
        return route.abort();
      });
      await use(blocked);
    },
    { auto: true },
  ],
});

test("P01 홈이 열리고 로그인 전 안내가 보인다", async ({ page, blocked }, info) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: /우리 회사도/ })).toBeVisible();
  await expect(page.getByText(/공고 수는 로그인하면 보여요/)).toBeVisible();
  await expect(page.getByRole("link", { name: "내 조건으로 공고 찾기" }).first()).toBeVisible();
  evidence(info, { blocked });
  await shot(page, info, "home");
});

test("P02 공고 찾기가 열리고 조건 칸이 보인다", async ({ page, blocked }, info) => {
  await page.goto("/find");
  await expect(page.getByRole("heading", { level: 1, name: "내 조건으로 공고 찾기" })).toBeVisible();
  await expect(page.getByRole("spinbutton", { name: /업력/ })).toBeEditable();
  await expect(page.getByRole("button", { name: "맞는 공고 찾기" })).toBeVisible();
  evidence(info, { blocked });
  await shot(page, info, "find");
});

test("P03 전체 공고 둘러보기는 로그인 안내를 보인다", async ({ page, blocked }, info) => {
  await page.goto("/find?view=all");
  await expect(page.getByRole("heading", { level: 1, name: /둘러보기/ })).toBeVisible();
  await expect(page.getByRole("main").getByText(/로그인이 필요합니다/).first()).toBeVisible();
  evidence(info, { blocked });
  await shot(page, info, "browse");
});

test("P04 공고 상세 주소는 로그인 안내를 보인다", async ({ page, blocked }, info) => {
  await page.goto(`/notices/${encodeURIComponent("KSTARTUP:178990")}`);
  await expect(page.getByRole("tablist", { name: "공고 상세" })).toBeVisible();
  await expect(page.getByRole("main").getByText(/로그인이 필요합니다/).first()).toBeVisible();
  evidence(info, { blocked });
  await shot(page, info, "detail");
});

test("P05 로그인 화면과 마이페이지 안내가 열린다", async ({ page, blocked }, info) => {
  await page.goto("/my");
  await expect(page.getByRole("heading", { name: "로그인하면 쓸 수 있어요" })).toBeVisible();
  await page.getByRole("main").getByRole("link", { name: "로그인", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "지원각 로그인" })).toBeVisible();
  evidence(info, { blocked });
  await shot(page, info, "login");
});
