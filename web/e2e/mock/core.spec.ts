// 가짜 API로 도는 핵심 시나리오. 화면과 Next 중계가 이어지는지만 본다(GraphRAG·모델·DB는 live 묶음).
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { expect, test } from "@playwright/test";

import { ask, fillProfile, noticeCard, shot, submitFind } from "../shared/ui";

const TITLE = "시험용 창업 도약 지원사업";
const NOTICE = `/notices/${encodeURIComponent("KSTARTUP:E2E001")}`;
const BROKEN_GRAPH = `/notices/${encodeURIComponent("KSTARTUP:E2E002")}`;
const FORM = join(__dirname, "../fixtures/application-form.docx");

test("M01 홈에서 조건을 넣어 공고를 찾고 상세로 간다", async ({ page }, info) => {
  await page.goto("/");
  await page.getByRole("link", { name: "내 조건으로 공고 찾기" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "내 조건으로 공고 찾기" })).toBeVisible();
  await fillProfile(page, { sido: "서울특별시", stage: "창업 후", age: "3", founderAge: "34", applicant: "일반기업", industry: "제조업" });
  await shot(page, info, "form");
  const res = await submitFind(page);
  expect(res.request().postDataJSON().profile).toMatchObject({ region: "REGION:1100000000", business_age_years: 3, founder_age: 34, pre_founder: false, industry_sectors: ["제조업"] });
  await expect(page.getByRole("tablist", { name: "판정 결과" }).getByRole("tab", { name: /조건 충족/ }).first()).toContainText("2");
  await noticeCard(page, TITLE).getByRole("link", { name: "공고 상세" }).click();
  await expect(page.getByRole("heading", { level: 1, name: TITLE })).toBeVisible();
  await expect(page.getByRole("tabpanel")).toContainText("서울 소재 창업 7년 이내");
  await shot(page, info, "detail");
});

test("M01-1 결과 위 질문에 답하면 조건에 넣고 다시 찾는다", async ({ page }, info) => {
  await page.goto("/find");
  await fillProfile(page, { sido: "서울특별시" });
  await submitFind(page);
  const box = page.getByRole("region", { name: "하나만 더 답하기" });
  await expect(box).toContainText("창업한 지 몇 년 됐나요?");
  await expect(box).toContainText("적어도 2건");
  await box.getByRole("spinbutton", { name: "질문 답: 업력" }).fill("3");
  const wait = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/eligibility" && r.request().method() === "POST");
  await box.getByRole("button", { name: "넣고 다시 찾기" }).click();
  expect((await wait).request().postDataJSON().profile).toMatchObject({ region: "REGION:1100000000", business_age_years: 3, pre_founder: false });
  await expect(page.getByText(/에서 0건으로 줄었습니다/)).toBeVisible();
  await expect(box).toHaveCount(0);
  await shot(page, info, "key-question");
});

test("M02 조건을 바꿔 다시 판정하면 표가 바뀐다", async ({ page }, info) => {
  await page.goto(`${NOTICE}?tab=verify`);
  await fillProfile(page, { sido: "서울특별시", age: "3" });
  await page.getByRole("button", { name: "다시 판정" }).click();
  const row = page.getByRole("tabpanel").getByRole("row").filter({ hasText: "창업 7년 이내" });
  await expect(row).toContainText("3년");
  await expect(row).toContainText("공고 조건에 맞음");
  await fillProfile(page, { age: "10" });
  await expect(page.getByRole("status").filter({ hasText: "입력값이 바뀌었습니다" })).toBeVisible();
  await page.getByRole("button", { name: "다시 판정" }).click();
  await expect(row).toContainText("공고 조건과 다름");
  await shot(page, info, "rejudged");
});

test("M03 판정 과정에 관계 그래프가 그려진다", async ({ page }, info) => {
  await page.goto(NOTICE);
  await page.getByRole("tab", { name: "판정 과정" }).click();
  const graph = page.getByRole("img", { name: "판정 경로 그래프" });
  await expect(graph).toBeVisible();
  await expect(graph).toContainText("중소기업창업 지원법");
  await page.getByText("관계 목록(글로 보기)").click();
  await expect(page.getByRole("cell", { name: "소속 법령" })).toBeVisible();
  await shot(page, info, "graph");
});

test("M04 그래프 DB가 꺼져도 판정은 보인다", async ({ page }, info) => {
  await page.goto(`${BROKEN_GRAPH}?tab=reasoning`);
  await expect(page.getByText(/그래프 DB가 꺼져 있거나/)).toBeVisible();
  await expect(page.getByRole("img", { name: "판정 경로 그래프" })).toHaveCount(0);
  await expect(page.getByText(/조건 2개:/)).toBeVisible();
  await shot(page, info, "graph-down");
});

test("M05 챗봇 답이 이어 붙고 인용을 누르면 원문이 열린다", async ({ page }, info) => {
  await page.goto(NOTICE);
  await page.getByRole("button", { name: "이 공고에 질문" }).first().click();
  const bot = page.getByRole("dialog", { name: "지원각 챗봇" });
  const events = await ask(page, bot, "지원 내용이 뭐야?");
  expect(events.at(-1)?.type).toBe("done");
  await expect(bot.getByText("사업화 자금을 최대 3천만원 지원합니다.").first()).toBeVisible();
  await expect(bot.getByText("인용됨", { exact: true })).toBeHidden();
  await bot.getByRole("button", { name: "1", exact: true }).click();
  await expect(bot.getByText("인용됨", { exact: true })).toBeVisible();
  await shot(page, info, "chat");
});

test("M06 답변이 도중에 끊기면 안내와 다시 시도가 보인다", async ({ page }, info) => {
  await page.goto("/chat");
  await ask(page, page, "끊김 시험");
  await expect(page.getByText(/서버와 연결이 끊겼습니다/).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "다시 시도" })).toBeEnabled();
  await shot(page, info, "chat-broken");
});

test("M07 양식을 올려 초안을 쓰고 파일로 받는다", async ({ page }, info) => {
  await page.goto("/find");
  await fillProfile(page, { sido: "서울특별시" });
  await submitFind(page);
  await noticeCard(page, TITLE).getByRole("link", { name: "신청서 만들기" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "신청서 만들기" })).toBeVisible();
  await page.getByLabel("양식 파일 고르기").setInputFiles(FORM);
  await expect(page.getByRole("heading", { level: 2, name: /2\. 작성/ })).toBeVisible();
  await expect(page.getByRole("textbox", { name: /상시근로자수/ })).toHaveValue("5명");
  await page.getByRole("textbox", { name: "기업명" }).fill("시험기업");
  await page.getByRole("textbox", { name: "사업 개요" }).fill("시험용 개요입니다.");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: /원본 양식으로 받기/ }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("신청서_초안.hwpx");
  expect((await readFile(await file.path())).subarray(0, 2).toString()).toBe("PK");
  await expect(page.getByText(/3칸을 채웠습니다/)).toBeVisible();
  await shot(page, info, "draft");
});

test("M08 일반 사용자는 관리자 화면이 거절된다", async ({ page }, info) => {
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "접근 권한이 없습니다" })).toBeVisible();
  await shot(page, info, "admin-denied");
  await page.getByRole("link", { name: "홈으로" }).click();
  await expect(page).toHaveURL("/");
});

test("M09 판정 서버 장애면 안내가 나오고 다시 시도하면 결과가 보인다", async ({ page }, info) => {
  await page.goto("/find");
  await page.getByText("검색어·출처로 좁히기").click();
  const query = page.getByRole("textbox", { name: "검색어(공고명·내용)" });
  await query.fill("장애");
  expect((await submitFind(page)).status()).toBe(503);
  await expect(page.getByRole("heading", { name: "지금은 결과를 가져올 수 없습니다" })).toBeVisible();
  await shot(page, info, "find-degraded");
  await query.fill("");
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(noticeCard(page, TITLE)).toBeVisible();
});

test("M10 우리 모델만 쓰기를 켜면 챗봇과 신청서 요청에 실리고 다시 열어도 남는다", async ({ page }, info) => {
  const bodies: Record<string, unknown>[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && ["/api/chat", "/api/applications/draft"].includes(new URL(r.url()).pathname)) bodies.push(r.postDataJSON());
  });
  await page.goto("/chat");
  const own = page.getByRole("switch", { name: /우리 모델만 쓰기/ });
  await expect(own).not.toBeChecked();
  await ask(page, page, "모델 장애 시험");
  await expect(page.getByText(/OpenAI로 다시 시도하지 않았습니다/)).toHaveCount(0);
  await own.check();
  await ask(page, page, "모델 장애 시험 다시");
  await expect(page.getByText(/OpenAI로 다시 시도하지 않았습니다/)).toBeVisible();
  expect(bodies.map((b) => b.own_model_only)).toEqual([false, true]);
  await shot(page, info, "own-model-chat");
  await page.setViewportSize({ width: 375, height: 812 });
  await shot(page, info, "own-model-chat-mobile");
  await page.setViewportSize({ width: 1280, height: 900 });

  await page.goto(`/apply/${encodeURIComponent("KSTARTUP:E2E001")}`);
  await page.getByLabel("양식 파일 고르기").setInputFiles(FORM);
  await expect(page.getByRole("heading", { level: 2, name: /2\. 작성/ })).toBeVisible();
  await expect(page.getByRole("switch", { name: /우리 모델만 쓰기/ }).first()).toBeChecked();
  expect(bodies.at(-1)?.own_model_only).toBe(true);
  await shot(page, info, "own-model-draft");
});
