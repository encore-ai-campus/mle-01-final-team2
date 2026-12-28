// 세 묶음(mock·live·prod)이 같이 쓰는 화면 조작. 요소는 역할과 이름으로만 찾는다.
import { expect, type Locator, type Page, type Response, type TestInfo } from "@playwright/test";

export type Profile = { sido?: string; age?: string; founderAge?: string; stage?: "창업 전(예비창업자)" | "창업 후"; applicant?: string; industry?: string };

/** 내 기업 조건 칸을 채운다(공고 찾기·공고 상세 공통) */
export async function fillProfile(root: Page | Locator, p: Profile): Promise<void> {
  if (p.sido) await root.getByRole("combobox", { name: /소재지: 시도/ }).selectOption({ label: p.sido });
  if (p.stage) {
    // 라디오는 화면에서 이름표가 덮고 있어 사람처럼 이름표를 누른다
    const group = root.getByRole("radiogroup", { name: "예비창업자" });
    await group.getByText(p.stage, { exact: true }).click();
    await expect(group.getByRole("radio", { name: p.stage })).toBeChecked();
  }
  if (p.age) await root.getByRole("spinbutton", { name: /업력/ }).fill(p.age);
  if (p.founderAge) await root.getByRole("spinbutton", { name: /대표자 만 나이/ }).fill(p.founderAge);
  if (p.applicant) await root.getByRole("checkbox", { name: `신청 대상: ${p.applicant}`, exact: true }).check();
  if (p.industry) await root.getByRole("checkbox", { name: `업종: ${p.industry}`, exact: true }).check();
}

/** '맞는 공고 찾기'를 누르고 판정 응답을 돌려준다 */
export async function submitFind(page: Page): Promise<Response> {
  const wait = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/eligibility" && r.request().method() === "POST");
  await page.getByRole("button", { name: "맞는 공고 찾기" }).click();
  return wait;
}

/** 제목으로 찾은 공고 카드 */
export const noticeCard = (page: Page, title: string): Locator =>
  page.locator("section").filter({ has: page.getByRole("heading", { level: 2 }).getByRole("link", { name: title, exact: true }) }).first();

export type ChatEvent = { type: string; [k: string]: unknown };

export function parseSse(text: string): ChatEvent[] {
  return text
    .replace(/\r\n/g, "\n")
    .split("\n\n")
    .map((b) => b.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("\n"))
    .filter(Boolean)
    .map((d) => JSON.parse(d) as ChatEvent);
}

/** 챗봇에 질문을 보내고 받은 이벤트를 돌려준다. 답이 화면에서 끝난 것까지 기다린다 */
export async function ask(page: Page, root: Page | Locator, question: string): Promise<ChatEvent[]> {
  const wait = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/chat");
  await root.getByRole("textbox", { name: "질문", exact: true }).fill(question);
  await root.getByRole("button", { name: "보내기" }).click();
  const res = await wait;
  expect(res.status(), "챗봇 응답 상태").toBe(200);
  const events = parseSse(await res.text());
  await expect(root.getByRole("button", { name: "답변 중지" })).toHaveCount(0);
  return events;
}

/** 화면 전체를 캡처해 결과에 붙인다 */
export async function shot(page: Page, info: TestInfo, name: string): Promise<void> {
  const path = info.outputPath(`${name}.png`);
  await page.screenshot({ path, fullPage: true });
  await info.attach(name, { path, contentType: "image/png" });
}

/** 무엇을 근거로 통과했는지 결과 파일(JSON)에 남긴다. 비밀값과 긴 원문은 넣지 않는다 */
export function evidence(info: TestInfo, data: Record<string, unknown>): void {
  info.annotations.push({ type: "evidence", description: JSON.stringify(data) });
}
