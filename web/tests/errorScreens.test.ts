// 오류 화면(app/error.tsx, app/global-error.tsx): 우리 말 안내와 갈 곳이 있고, 내부 오류 내용은 나오지 않는다. 2026-12-22.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh() {} }) }));
vi.mock("@/components/Gaki", () => ({ default: () => null }));

const error = Object.assign(new Error("connect ECONNREFUSED 10.0.0.1:8000"), { digest: "1234567890" });

describe.each(["error", "global-error"])("app/%s.tsx", (name) => {
  it("다시 시도와 홈으로를 보이고 오류 내용은 숨긴다", async () => {
    const mod = name === "error" ? await import("../app/error") : await import("../app/global-error");
    const html = renderToStaticMarkup(createElement(mod.default as React.FC<{ error: Error; reset: () => void }>, { error, reset() {} }));
    expect(html).toContain("다시 시도");
    expect(html).toMatch(/<a href="\/"[^>]*>홈으로/);
    expect(html).not.toMatch(/ECONNREFUSED|10\.0\.0\.1|1234567890/);
    if (name === "global-error") expect(html).toMatch(/^<html lang="ko">/); // layout을 대신하므로 스스로 html을 그린다
  });
});
