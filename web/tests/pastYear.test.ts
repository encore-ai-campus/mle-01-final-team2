import { expect, test } from "vitest";

import { pastYear } from "@/lib/labels";

const now = new Date(2027, 0, 2);
test("해가 지나고 마감일이 없는 공고만 알린다", () => {
  expect(pastYear("2026년 스타트업 법률지원사업 모집 공고", null, now)).toBe(true);
  expect(pastYear("2026년 스타트업 법률지원사업 모집 공고", "", now)).toBe(true);
  expect(pastYear("2026년 연구개발사업 공고", "2027-01-29", now)).toBe(false);
  expect(pastYear("2026~2027년 수출지원사업 공고", null, now)).toBe(false);
  expect(pastYear("2027년 창업지원사업 공고", null, now)).toBe(false);
  expect(pastYear("창업지원사업 공고", null, now)).toBe(false);
  expect(pastYear(undefined, undefined, now)).toBe(false);
  expect(pastYear("2026년 공고", null, new Date(2026, 11, 31))).toBe(false);
});
