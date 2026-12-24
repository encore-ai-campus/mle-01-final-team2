// 2026-12-15 화면 문구 정리: 내부 코드가 화면에 보이지 않는지, 반복 문구·중복 줄이 빠지는지
import { describe, expect, it } from "vitest";
import { REVIEW_PENDING_REASONS, dDayText, reasonLabel, verdictView } from "@/lib/labels";
import { hintText, isGarbled, reasonParts } from "@/lib/reason";
import { dedupeRelated } from "@/lib/related";
import { groupRegions } from "@/lib/regions";

describe("reasonLabel", () => {
  it("평가기 사유 코드는 한국어 문구로 바꾼다", () => {
    expect(reasonLabel("GOLD_REQUIREMENTS_EMPTY")).toBe("자동으로 따질 자격 조건을 찾지 못함");
    expect(reasonLabel("REQ_UNPARSED")).toContain("검수");
  });
  it("모르는 코드는 빈 문자열(코드를 그대로 보이지 않는다)", () => {
    expect(reasonLabel("SOME_NEW_CODE")).toBe("");
  });
  it("검수 전 사유 묶음에 GOLD_REQUIREMENTS_EMPTY가 들어 있다", () => {
    expect(REVIEW_PENDING_REASONS.has("GOLD_REQUIREMENTS_EMPTY")).toBe(true);
    expect(REVIEW_PENDING_REASONS.has("UNKNOWN_CONDITION")).toBe(false);
  });
});

describe("verdictView", () => {
  it("확인 필요를 기본 조건 충족 여부로 나눈다(목록·상세·챗봇이 같은 글자)", () => {
    expect(verdictView("NEEDS_CHECK", true)).toMatchObject({ key: "BASIC_MET", mark: "◐ 기본 조건 충족 · 개별 조건 확인" });
    expect(verdictView("NEEDS_CHECK", false)).toMatchObject({ key: "NEEDS_CHECK", mark: "? 기본 조건 확인 필요" });
    expect(verdictView("NEEDS_CHECK").text).toBe("기본 조건 확인 필요"); // 예전 대화 기록에는 basic_met가 없다
  });
  it("충족·미충족은 basic_met와 상관없이 그대로다", () => {
    expect(verdictView("ELIGIBLE", true)).toMatchObject({ key: "ELIGIBLE", mark: "✓ 조건 충족(참고)" });
    expect(verdictView("NOT_ELIGIBLE", true).text).toBe("조건 미충족");
  });
});

describe("reasonParts", () => {
  const base = { verdict: "NEEDS_CHECK", conditions: [], region_label: "서울", deadline: "2026-12-18", d_day: 3 };
  it("확인 필요 공고에 '자동 판정으로 걸린 조건 없음'을 붙이지 않는다", () => {
    expect(reasonParts(base, { userSido: "서울특별시" }).join(" ")).not.toContain("자동 판정으로 걸린 조건 없음");
  });
  it("마감은 카드 위 D-day와 겹쳐 넣지 않는다", () => {
    expect(reasonParts(base, { userSido: "서울특별시" })).toEqual(["서울특별시 대상(구·군 범위는 원문 확인)"]);
  });
});

describe("hintText", () => {
  it("입력값 안내를 '내 입력 · …'로 줄인다", () => {
    expect(hintText("입력한 소재지: 서울특별시")).toBe("내 입력 · 소재지: 서울특별시");
    expect(hintText("중소기업확인서 보유로 입력했습니다")).toBe("내 입력 · 중소기업확인서 보유");
    expect(hintText("중소기업 예정으로 입력했습니다")).toBe("내 입력 · 중소기업 예정");
  });
  it("미입력 안내는 그대로 둔다", () => {
    expect(hintText("소재지를 입력하지 않았습니다")).toBe("소재지를 입력하지 않았습니다");
  });
});

describe("dedupeRelated", () => {
  it("제목(공백 무시)·지역·마감이 같으면 한 줄만", () => {
    const list = [
      { notice_id: "a", title: "2026년 청년일자리 도약장려금 참여기업 모집 공고", region_label: "전국", deadline: null },
      { notice_id: "b", title: "2026년 청년일자리도약장려금 참여기업 모집 공고", region_label: "전국", deadline: null },
      { notice_id: "c", title: "2026년 청년일자리도약장려금 참여기업 모집 공고", region_label: "서울", deadline: null },
    ];
    expect(dedupeRelated(list).map((x) => x.notice_id)).toEqual(["a", "c"]);
  });
});

describe("groupRegions 순서", () => {
  it("새 코드 시도는 서울 바로 다음이 아니라 맨 뒤에 둔다", () => {
    const sido = (c: string, name: string) => ({ id: `REGION:${c}00000000`, name, full_name: name, level: "SIDO" });
    const order = groupRegions([sido("50", "제주특별자치도"), sido("12", "전남광주통합특별시"), sido("26", "부산광역시"), sido("11", "서울특별시"), sido("51", "강원특별자치도")]).map((g) => g.sido.name);
    expect(order).toEqual(["서울특별시", "부산광역시", "강원특별자치도", "제주특별자치도", "전남광주통합특별시"]);
  });
});

import { staleText } from "@/lib/stale";
describe("staleText", () => {
  it("가장 오래된 수집 시각으로 며칠 늦었는지 말한다", () => {
    const t = staleText({ BIZINFO: "2026-11-29T01:09:00+09:00", KSTARTUP: "2026-12-10T00:00:00+09:00" }, new Date("2026-12-15T09:00:00+09:00"));
    expect(t).toContain("16일 전(11/29)");
  });
  it("시각이 없으면 일반 안내", () => {
    expect(staleText(undefined)).toContain("수집이 늦어져");
  });
});

describe("화면 정비 2차(2026-12-15)", () => {
  it("깨진 첨부 문장을 알아본다", () => {
    expect(isGarbled("업력연 DHE] ' 기 준 피보험자 +’ x 1,900 만 원 이상 기업 ( 업 력 1 년 미만 기업 매출액 요건 x)")).toBe(true);
    expect(isGarbled("관내 중소기업 영위자로 사업자등록 후 6개월 이상 경과된 자")).toBe(false);
    expect(isGarbled("(기업소재지)「중소기업기본법」 제2조에 따른 중소기업으로서, 본사 또는 독립된 사업장(지사 등)이 서울특별시에 소재하며")).toBe(false);
    expect(isGarbled("¡ 신청대상 : 중랑구 관내 사업장을 둔 중소기업 및 소상공인")).toBe(false);
  });
  it("입력값의 .0은 떼고, 오늘 마감은 말로", () => {
    expect(hintText("입력한 업력: 2.0년")).toBe("내 입력 · 업력: 2년");
    expect(hintText("입력한 업력: 2.5년")).toBe("내 입력 · 업력: 2.5년");
    expect(dDayText(0)).toBe("오늘 마감");
  });
});
