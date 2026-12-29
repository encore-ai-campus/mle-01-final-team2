// 멘토 피드백 화면(2026-12-29): 서류 보유 확인·파일 이름, 캘린더 탭, 메일의 관심 공고 추가, 받은 메일 이력.
// 로그인·보관함은 브라우저 안에서 가짜로 답한다(실제 Supabase에 닿지 않는다).
import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

import { shot } from "../shared/ui";

const NID = "KSTARTUP:E2E001";
const TITLE = "시험용 창업 도약 지원사업";
const NOTICE = `/notices/${encodeURIComponent(NID)}`;
const UID = "00000000-0000-4000-8000-0000000000e2";
const SB = "https://e2e.supabase.test";
const key = (at: number, type: string, name: string) => `${at}.${type}-${Buffer.from(name).toString("base64url")}`;
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*" };

test.use({ bypassCSP: true });

/** 로그인한 사용자. 관심 공고·보관함은 이 화면에서만 산다 */
async function signIn(page: Page, { saved = [] as Record<string, unknown>[], files = [] as { name: string; days: number }[] } = {}) {
  const user = { id: UID, aud: "authenticated", role: "authenticated", email: "e2e@example.test", app_metadata: {}, user_metadata: {}, created_at: "2026-01-01T00:00:00Z" };
  const jwt = ["{}", JSON.stringify({ sub: UID, exp: 4102444800 }), "x"].map((x) => Buffer.from(x).toString("base64url")).join(".");
  await page.addInitScript(
    ([k, v]) => localStorage.setItem(k, v),
    ["sb-e2e-auth-token", JSON.stringify({ access_token: jwt, refresh_token: "r", token_type: "bearer", expires_in: 3600, expires_at: 4102444800, user })],
  );
  const objects = files.map((f, i) => ({ id: `f${i}`, name: f.name, created_at: new Date(Date.now() - f.days * 86_400_000).toISOString(), metadata: { size: 1000 } }));
  const put: string[] = [];
  await page.route("**/api/auth/config", (r) => r.fulfill({ json: { enabled: true, url: SB, publishable_key: "sb_publishable_e2e", providers: ["email"] } }));
  await page.route("**/api/me", (r) => r.fulfill({ json: { user_id: UID, role: "user", dev: false, email: user.email } }));
  await page.route("**/api/me/saved-notices**", async (r) => {
    if (r.request().method() === "PUT") {
      const id = decodeURIComponent(new URL(r.request().url()).pathname.split("/").pop()!);
      put.push(id);
      return r.fulfill({ json: { notice_id: id, saved: true } });
    }
    return r.fulfill({ json: { items: saved, total: saved.length } });
  });
  await page.route("**/api/me/alerts", (r) => r.fulfill({ json: { email_enabled: true, deadline_days: 3, new_notices: true, new_notice_frequency: "daily", doc_reminder: false, condition_id: null, conditions: [], consent_at: "2026-12-01T00:00:00Z", updated_at: null } }));
  await page.route("**/api/me/alert-deliveries", (r) =>
    r.fulfill({
      json: {
        items: [
          { kind: "DEADLINE", notice_id: NID, title: TITLE, deadline: "2026-12-30", sent_at: "2026-12-29T00:00:03Z", status: "SENT" },
          { kind: "DOC_RENEW", notice_id: null, title: "국세 납세증명서", deadline: null, sent_at: "2026-12-29T00:00:03Z", status: "SENT" },
          { kind: "NEW_NOTICE", notice_id: "BIZINFO:x", title: null, deadline: null, sent_at: "2026-12-28T00:00:03Z", status: "SENT" },
        ],
      },
    }),
  );
  await page.route(`${SB}/**`, async (r) => {
    const u = new URL(r.request().url());
    const m = r.request().method();
    if (m === "OPTIONS") return r.fulfill({ status: 200, headers: CORS });
    if (u.pathname.includes("/object/list/")) return r.fulfill({ headers: CORS, json: objects });
    if (u.pathname.startsWith("/storage/v1/object/") && m === "GET") return r.fulfill({ headers: CORS, contentType: "application/pdf", body: "%PDF-1.4 e2e" });
    if (u.pathname.startsWith("/storage/v1/object/") && m === "POST") {
      objects.unshift({ id: "new", name: decodeURIComponent(u.pathname.split("/").pop()!), created_at: new Date().toISOString(), metadata: { size: 10 } });
      return r.fulfill({ headers: CORS, json: { Key: "k", Id: "new" } });
    }
    if (u.pathname === "/rest/v1/consents") return r.fulfill({ headers: CORS, json: [{ store_documents: true }] });
    if (u.pathname === "/auth/v1/user") return r.fulfill({ headers: CORS, json: user });
    return r.fulfill({ headers: CORS, json: [] });
  });
  return { put };
}

/** 제출 서류가 적힌 공고 */
async function noticeWithDocs(page: Page) {
  await page.route(`**/api/notices/${encodeURIComponent(NID)}`, async (r) => {
    const res = await r.fetch();
    const d = await res.json();
    d.sections.push({ chunk_id: "docs", section: "apply_method", origin: "API", text: "제출 서류: 사업자등록증, 국세 납세증명서, 중소기업확인서", source_span: null });
    return r.fulfill({ json: d });
  });
}
const savedItem = (stage: string) => ({ notice_id: NID, title: TITLE, deadline: new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10), source: "KSTARTUP", organization: "시험 기관", known: true, created_at: "2026-12-20T00:00:00Z", stage, memo: null });

test("M20 공고의 필수 서류마다 보유·추가 필요를 보이고 올리면 바로 바뀐다", async ({ page }, info) => {
  await signIn(page, { files: [{ name: key(1, "biz_reg", "사업자등록증.pdf"), days: 5 }, { name: key(2, "national_tax", "국세.pdf"), days: 200 }] });
  await noticeWithDocs(page);
  await page.goto(NOTICE);
  await expect(page.getByText("3개 중 2개 보유")).toBeVisible();
  const row = (t: string) => page.locator(".doc-check li").filter({ hasText: t });
  await expect(row("사업자등록증")).toContainText("보유");
  await expect(row("국세 납세증명서")).toContainText("발급일 확인");
  await expect(row("중소기업확인서")).toContainText("추가 필요");
  await shot(page, info, "docs");
  await row("중소기업확인서").locator("input[type=file]").setInputFiles({ name: "확인서.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 e2e") });
  await expect(page.getByText("3개 중 3개 보유")).toBeVisible();
  await expect(row("중소기업확인서").locator(".doc-state")).toHaveText("보유");
});

test("M21 올린 서류를 원래 한글 이름으로 받고 반년 지난 서류를 알린다", async ({ page }, info) => {
  await signIn(page, { files: [{ name: key(1, "biz_reg", "사업자 등록증(최종).pdf".normalize("NFD")), days: 190 }] });
  await page.goto("/my/docs");
  await expect(page.getByText("올린 지 190일 · 갱신 필요")).toBeVisible();
  await shot(page, info, "renew");
  const wait = page.waitForEvent("download");
  await page.getByRole("button", { name: "사업자 등록증(최종).pdf", exact: true }).click();
  expect((await wait).suggestedFilename()).toBe("사업자 등록증(최종).pdf");
});

test("M22 캘린더 탭에서 마감일을 보고 엑셀 표로 받는다", async ({ page }, info) => {
  await page.clock.setFixedTime(new Date("2026-12-15T03:00:00Z"));
  await signIn(page, { saved: [{ ...savedItem("preparing"), deadline: "2026-12-18" }] });
  await page.goto("/");
  await page.getByRole("navigation").first().getByRole("link", { name: "캘린더", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "마감 캘린더" })).toBeVisible();
  await expect(page.getByRole("link", { name: `구글 캘린더에 넣기: ${TITLE}` })).toHaveAttribute("href", /^https:\/\/calendar\.google\.com\/.*action=TEMPLATE/);
  await shot(page, info, "calendar");
  const wait = page.waitForEvent("download");
  await page.getByRole("button", { name: /엑셀 표로 내보내기/ }).click();
  const file = await wait;
  expect(file.suggestedFilename()).toBe("지원각_관심공고_마감일.csv");
  expect(await readFile(await file.path(), "utf-8")).toContain(TITLE);
});

test("M23 공고의 '캘린더에 추가'는 파일을 받지 않고 캘린더에 넣는다", async ({ page }) => {
  const { put } = await signIn(page);
  let downloads = 0;
  page.on("download", () => downloads++);
  await page.goto(NOTICE);
  await page.getByRole("button", { name: "캘린더에 추가" }).click();
  await expect(page.getByRole("link", { name: "캘린더에서 보기" })).toBeVisible();
  expect(put).toEqual([NID]);
  expect(downloads).toBe(0);
});

test("M24 메일의 '관심 공고에 추가'는 한 번만 넣고 빼지 않는다", async ({ page }, info) => {
  const { put } = await signIn(page);
  await page.goto(`${NOTICE}?save=1`);
  await expect(page.getByText("관심 공고에 추가했습니다.")).toBeVisible();
  await expect(page).not.toHaveURL(/save=1/);
  expect(put).toEqual([NID]);
  await shot(page, info, "saved-from-mail");
});

test("M25 이미 관심 공고면 그대로 두고, 제출한 공고는 마감 임박 띠에서 뺀다", async ({ page }) => {
  const { put } = await signIn(page, { saved: [savedItem("submitted")] });
  await page.goto(`${NOTICE}?save=1`);
  await expect(page.getByText("이미 관심 공고에 있습니다.")).toBeVisible();
  expect(put).toEqual([]);
  await page.goto("/find");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(page.getByText(/관심 공고 마감 임박/)).toHaveCount(0);
});

test("M26 마이페이지에서 받은 메일 이력과 알림 종류를 본다", async ({ page }, info) => {
  await signIn(page);
  await page.goto("/my/alerts");
  await expect(page.getByText("서류 갱신 알림(보관함에 올린 지 반년마다)")).toBeVisible();
  const mail = page.locator(".mail-history > li").first();
  await expect(mail).toContainText("관심 공고 마감 임박 1건 · 서류 갱신 1건");
  await mail.locator("summary").click();
  await expect(mail.getByRole("link", { name: TITLE })).toBeVisible();
  await shot(page, info, "history");
});

test("M27 준비 중인 공고 카드에 더 필요한 서류가 보인다", async ({ page }, info) => {
  await signIn(page, { saved: [savedItem("preparing")], files: [{ name: key(1, "biz_reg", "사업자등록증.pdf"), days: 5 }] });
  await noticeWithDocs(page);
  await page.goto("/saved");
  await expect(page.locator(".app-docs")).toContainText("서류 1/3 보유 · 추가 필요: 국세 납세증명서, 중소기업확인서");
  await shot(page, info, "board");
});
