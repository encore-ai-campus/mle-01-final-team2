// 관리자 목록 화면의 필터가 중간 프록시(app/api/admin/*)에서 버려지지 않는지 본다.
// 2026-12-22: 프록시 허용 목록에 tier·status가 빠져, 골라도 목록이 그대로였다.
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET as audit } from "@/app/api/admin/audit-logs/route";
import { GET as changes } from "@/app/api/admin/changes/route";
import { GET as reports } from "@/app/api/admin/reports/route";
import { GET as reviews } from "@/app/api/admin/reviews/route";

afterEach(() => vi.unstubAllGlobals());

/** 화면 코드가 목록 요청에 싣는 쿼리 이름(new URLSearchParams({...})와 p.set("이름", ...)). */
function sentByPage(file: string): string[] {
  const src = readFileSync(new URL(`../${file}`, import.meta.url), "utf-8");
  const init = src.match(/const p = new URLSearchParams\(\{([^}]*)\}\)/)?.[1] ?? "";
  return [...init.split(",").map((x) => x.split(":")[0].trim()), ...[...src.matchAll(/\bp\.set\("(\w+)"/g)].map((m) => m[1])].filter(Boolean);
}

async function forwarded(get: (req: Request) => Promise<Response>, qs: URLSearchParams): Promise<URLSearchParams> {
  const f = vi.fn(async (_url: string) => new Response("{}"));
  vi.stubGlobal("fetch", f);
  await get(new Request(`http://web.test/api?${qs}`));
  return new URL(f.mock.calls[0][0]).searchParams;
}

describe("관리자 목록 필터 전달", () => {
  it.each([
    ["요건 검수 큐", "app/admin/reviews/page.tsx", reviews, "tier"],
    ["오류 제보", "app/admin/reports/page.tsx", reports, "status"],
    ["감사 로그", "app/admin/audit/page.tsx", audit, "allowed"],
    ["공고 변경", "app/admin/changes/page.tsx", changes, "state"],
  ] as const)("%s: 화면이 보내는 필터를 모두 API로 넘긴다", async (_name, file, get, must) => {
    const keys = sentByPage(file);
    expect(keys).toContain(must);
    expect(keys).toContain("offset");
    const out = await forwarded(get, new URLSearchParams(keys.map((k) => [k, `v-${k}`])));
    expect(Object.fromEntries(out)).toEqual(Object.fromEntries(keys.map((k) => [k, `v-${k}`])));
  });
});
