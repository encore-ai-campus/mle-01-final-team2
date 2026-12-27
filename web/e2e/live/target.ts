// 시험할 공고를 실행할 때 고른다. 공고 번호를 박아 두면 마감일이 지날 때 시험이 깨진다.
import { test as base, expect } from "@playwright/test";

const API = "http://localhost:8107";
export const PROFILE = { sido: "서울특별시", stage: "창업 후", age: "3", founderAge: "34", applicant: "일반기업" } as const;
export const OTHER_SIDO = "경상북도";

export type Target = { id: string; title: string; seoul: Record<string, number>; other: Record<string, number>; kinds: Record<string, number> };
type Judged = { by_result: Record<string, number> };
type Listed = { notice_id: string; title: string; conditions: unknown[] };

export const test = base.extend<object, { target: Target; modelReady: boolean }>({
  target: [
    async ({ playwright }, use) => {
      const api = await playwright.request.newContext({ baseURL: API, timeout: 60_000 });
      const concepts = await (await api.get("/api/concepts?scheme=region")).json();
      const region = (name: string): string => concepts.items.find((r: { name: string }) => r.name === name).id;
      const body = (sido: string) => ({ profile: { region: region(sido), business_age_years: 3, founder_age: 34, pre_founder: false, applicant_type: ["일반기업"] } });
      const list = await (await api.post("/api/eligibility", { data: { ...body(PROFILE.sido), question: "", top: 2000, full_list: true, source: "KSTARTUP" } })).json();
      const judge = async (id: string, sido: string): Promise<Judged> => (await api.post(`/api/eligibility/${encodeURIComponent(id)}`, { data: body(sido) })).json();
      let found: Target | null = null;
      // 조건이 5개 이상이고, 지역을 바꾸면 결과가 달라지고, 그래프에 법령 정의까지 이어진 모집 중 공고
      for (const n of (list.results as Listed[]).filter((r) => r.conditions.length >= 5)) {
        const [a, b] = [await judge(n.notice_id, PROFILE.sido), await judge(n.notice_id, OTHER_SIDO)];
        if ((a.by_result.SATISFIED ?? 0) === (b.by_result.SATISFIED ?? 0)) continue;
        const graph = await (await api.get("/api/graph/path", { params: { notice_id: n.notice_id, region: region(PROFILE.sido) } })).json();
        const kinds: Record<string, number> = {};
        for (const node of graph.nodes ?? []) kinds[node.kind] = (kinds[node.kind] ?? 0) + 1;
        if (!kinds.Definition || !kinds.ExternalLaw) continue;
        found = { id: n.notice_id, title: n.title, seoul: a.by_result, other: b.by_result, kinds };
        break;
      }
      await api.dispose();
      if (!found) throw new Error("조건에 맞는 시험용 공고가 없습니다(모집 중 K-Startup, 조건 5개 이상, 지역 따라 결과가 달라짐, 법령 정의 연결).");
      await use(found);
    },
    { scope: "worker", timeout: 120_000 },
  ],
  // 9B(vLLM)가 실제로 연결됐는지. 없으면 모델 시나리오는 건너뛰고 '못 함'으로 센다(다른 모델로 바꾸지 않는다)
  modelReady: [
    async ({ playwright }, use) => {
      const api = await playwright.request.newContext({ baseURL: API });
      const { providers } = await (await api.get("/health/llm")).json();
      await api.dispose();
      await use(Object.entries(providers as Record<string, boolean>).some(([name, ok]) => name.startsWith("vllm") && ok));
    },
    { scope: "worker", timeout: 60_000 },
  ],
});
export { expect };
