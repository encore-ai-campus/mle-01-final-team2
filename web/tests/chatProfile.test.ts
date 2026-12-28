import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setChatOwner } from "@/lib/chat";
import { claimProfile, EMPTY_PROFILE, extraConditions, loadProfile, saveProfile, toApiProfile, toChatProfile } from "@/lib/profile";

const find = { ...EMPTY_PROFILE, region: "R41", pre_founder: "no", business_age_years: "20", founder_age: "34", applicant_type: ["일반기업"], employees: "30" };
const chat = { region: "R41", pre_founder: "no", business_age_years: "20", founder_age: "34" };

describe("toChatProfile", () => {
  it("공고 찾기와 같은 조건을 모두 보낸다", () => {
    expect(toChatProfile(find, chat)).toEqual(toApiProfile(find));
    expect(toChatProfile(find, chat)).toMatchObject({ applicant_type: ["일반기업"], employees: 30 });
  });
  it("챗봇 창에서 고친 값이 먼저다", () => {
    expect(toChatProfile(find, { ...chat, region: "", founder_age: "50" })).toMatchObject({ region: null, founder_age: 50, employees: 30 });
  });
  it("업력을 고치면 앞서 넣은 개시일은 보내지 않는다", () => {
    const dated = { ...find, business_age_years: "", business_start_date: "2020-01-01" };
    expect(toChatProfile(dated, { ...chat, business_age_years: "" }).business_start_date).toBe("2020-01-01");
    expect(toChatProfile(dated, { ...chat, business_age_years: "3" })).toMatchObject({ business_start_date: null, business_age_years: 3 });
  });
  it("공고 찾기를 쓰지 않았으면 챗봇 창의 값만 보낸다", () => {
    expect(toChatProfile(null, chat)).toMatchObject({ region: "R41", applicant_type: null, employees: null });
  });
});

it("함께 보내는 조건을 접힌 줄에 보인다", () => {
  expect(extraConditions(find)).toEqual(["일반기업", "직원 30명"]);
  expect(extraConditions(null)).toEqual([]);
});

it("숫자 칸이 비어도 저장한 생년월일로 판정하면 접힌 줄에 보인다", () => {
  const dated = { ...EMPTY_PROFILE, birth_date: "1980-01-01" };
  const blank = { region: "", pre_founder: "", business_age_years: "", founder_age: "" };
  expect(extraConditions(dated, blank)).toEqual(["생년월일"]);
  expect(extraConditions(dated, { ...blank, founder_age: "50" })).toEqual([]);
});

describe("조건 지우기", () => {
  const box = new Map<string, string>();
  beforeEach(() => {
    box.clear();
    const storage = { getItem: (k: string) => box.get(k) ?? null, setItem: (k: string, v: string) => void box.set(k, v), removeItem: (k: string) => void box.delete(k) };
    vi.stubGlobal("sessionStorage", storage);
    vi.stubGlobal("window", { sessionStorage: storage, dispatchEvent: () => true });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("다른 사용자로 바뀌면 앞사람 조건을 지우고, 익명에서 로그인하면 남긴다", () => {
    saveProfile(find);
    setChatOwner(null);
    setChatOwner("A");
    expect(loadProfile()?.employees).toBe("30");
    setChatOwner("B");
    expect(loadProfile()).toBeNull();
  });
  it("화면을 새로 연 뒤 다른 사용자가 로그인해도 앞사람 조건을 지운다", () => {
    saveProfile(find);
    claimProfile("A");
    claimProfile("A");
    expect(loadProfile()?.employees).toBe("30");
    claimProfile("B");
    expect(loadProfile()).toBeNull();
    saveProfile(find);
    claimProfile("B");
    expect(loadProfile()?.employees).toBe("30");
  });
});
